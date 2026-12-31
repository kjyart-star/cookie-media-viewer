"""「자막 설정」 패널: 영상 화면 오른쪽에 겹쳐 뜬다(영상은 안 줄어듦). 바꾸는 즉시 반영·저장.
위젯은 포커스를 받지 않아(숫자칸만 눌렀을 때) 열려 있어도 재생·단축키가 그대로 된다."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QScrollArea,
    QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from .. import subtitles as S
from ..media import disp
from . import submenu, subtransui, theme
from .combo import Combo
from .controls import MiniSlider
from .i18n import language, tr

WIDTH = 300
SWATCHES = ("#FFFFFFFF", "#FFFFE45C", "#FF6FE3FF", "#FF8CF07A", "#FFE8A33D", "#FF000000")

QSS = f"""
QFrame#subpanel {{ background: rgba(23,23,26,242); border-left: 1px solid {theme.LINE}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QLabel#head {{ font-size: 13px; font-weight: 600; }}
QLabel#dim {{ color: {theme.FG_DIM}; }}
QCheckBox::indicator {{ width: 12px; height: 12px; border: 1px solid {theme.FG_DIM}; border-radius: 3px; }}
QCheckBox::indicator:checked {{ background: {theme.ACCENT}; border-color: {theme.ACCENT}; }}
QCheckBox::indicator:disabled {{ border-color: {theme.FG_OFF}; }}
QCheckBox:disabled {{ color: {theme.FG_OFF}; }}
QToolButton#kindbtn {{ min-height: 22px; }}
QToolButton#wide {{ border: 1px solid {theme.LINE}; background: {theme.BG2}; min-height: 24px; }}
QToolButton#wide:hover {{ background: {theme.BG3}; }}
QToolButton#wide:disabled {{ color: {theme.FG_OFF}; }}
"""


class _Slider(MiniSlider):
    def __init__(self, lo: int, hi: int):
        super().__init__()
        self.setRange(lo, hi)
        self.setFocusPolicy(Qt.NoFocus)

    def wheelEvent(self, e):      # 휠은 패널 스크롤에(지나가다 값이 바뀌지 않게)
        e.ignore()


class _Combo(Combo):              # 펼침 표시(∨)는 Combo 가 그린다
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.NoFocus)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)     # 긴 트랙·글꼴 이름이 패널을 넓히지 않게

    def wheelEvent(self, e):
        e.ignore()


def _qcolor(s: str) -> QColor:
    return QColor.fromString(s)           # #AARRGGBB


class SubPanel(QFrame):
    def __init__(self, win):
        super().__init__(win.canvas)
        self.win = win
        self.second = False               # 지연·위치가 지금 다루는 자막(False 기본 / True 보조)
        self._key = None
        self._lang = None
        self._texts: list = []            # (위젯 글 바꾸는 함수, 문구 키)
        self.setObjectName("subpanel")
        self.setStyleSheet(QSS)
        self.setCursor(Qt.ArrowCursor)
        self.setContextMenuPolicy(Qt.PreventContextMenu)
        self.hide()
        self._build()
        win.canvas.installEventFilter(self)

    # ---------------- 구성 ----------------
    def _t(self, setter, key: str):
        self._texts.append((setter, key))

    def _label(self, key: str, name: str = "", width: int = 0) -> QLabel:
        lb = QLabel()
        if name:
            lb.setObjectName(name)
        if width:
            lb.setFixedWidth(width)
        self._t(lb.setText, key)
        return lb

    def _button(self, key: str, fn, name: str = "wide") -> QToolButton:
        b = QToolButton()
        b.setObjectName(name)
        b.setFocusPolicy(Qt.NoFocus)
        b.setSizePolicy(b.sizePolicy().horizontalPolicy().Expanding, b.sizePolicy().verticalPolicy())
        b.clicked.connect(lambda _c=False: fn())
        self._t(b.setText, key)
        return b

    def _reset_button(self, fn) -> QToolButton:
        b = QToolButton()
        b.setText("↺")
        b.setFixedSize(20, 22)
        b.setFocusPolicy(Qt.NoFocus)
        b.clicked.connect(lambda _c=False: fn())
        self._t(b.setToolTip, "subset.reset")
        return b

    @staticmethod
    def _row(*items) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(6)
        for w in items:
            if isinstance(w, int):
                h.addStretch(w)
            else:
                w.setAttribute(Qt.WA_LayoutUsesWidgetRect)
                h.addWidget(w, 1 if isinstance(w, (MiniSlider, QComboBox)) else 0)
        return h

    def _line(self) -> QFrame:
        f = QFrame()
        f.setFixedHeight(1)
        f.setStyleSheet(f"background:{theme.LINE};")
        return f

    def _swatches(self, pref: str, label: QLabel | None = None, reset: QToolButton | None = None) -> QHBoxLayout:
        """색 견본 한 줄. label·reset 을 주면 같은 줄 앞·끝에, 아니면 라벨 폭만큼 들여 쓴다."""
        h = QHBoxLayout()
        h.setSpacing(4)
        if label is None:
            h.addSpacing(60)
        else:
            h.addWidget(label)
            h.addSpacing(2)
        self.swatches[pref] = []
        for c in SWATCHES:
            b = QToolButton()
            b.setFixedSize(20, 20)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(f"#{c[3:]}")
            b.clicked.connect(lambda _c=False, c=c: self._set(pref, c))
            self.swatches[pref].append((c, b))
            h.addWidget(b)
        other = QToolButton()
        other.setObjectName("wide")
        other.setText("…")
        other.setFixedSize(28, 20)
        other.setStyleSheet("min-height:0;")
        other.setFocusPolicy(Qt.NoFocus)
        other.clicked.connect(lambda _c=False: self.pick_color(pref))
        self._t(other.setToolTip, "subset.other_color")
        self.other_color[pref] = other
        h.addWidget(other)
        h.addStretch(1)
        if reset is not None:
            h.addWidget(reset)
        return h

    def _build(self):
        self.swatches: dict = {}
        self.other_color: dict = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(1, 0, 0, 0)
        root.setSpacing(0)
        close = QToolButton()
        close.setText("✕")
        close.setFixedSize(24, 24)
        close.setFocusPolicy(Qt.NoFocus)
        close.clicked.connect(lambda _c=False: self.close_panel())
        self._t(close.setToolTip, "subset.close")
        self.btn_close = close
        head = self._row(self._label("subset.title", "head"), 1, close)
        head.setContentsMargins(12, 6, 8, 4)
        root.addLayout(head)
        root.addWidget(self._line())

        self.scroll = QScrollArea()
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(12, 10, 12, 12)
        v.setSpacing(7)
        self.scroll.setWidget(body)
        root.addWidget(self.scroll, 1)

        self.lbl_none = self._label("say.no_sub", "dim")
        v.addWidget(self.lbl_none)
        self.chk, self.combo = [], []
        for second, key in ((False, "subset.primary"), (True, "subset.secondary")):
            c = QCheckBox()
            c.setFocusPolicy(Qt.NoFocus)
            c.clicked.connect(lambda on, s=second: self._track_toggled(s, on))
            self._t(c.setText, key)
            box = _Combo()
            box.activated.connect(lambda _i, s=second: self._track_picked(s))
            v.addWidget(c)
            v.addWidget(box)
            self.chk.append(c)
            self.combo.append(box)
        self.both = QCheckBox()               # 번역과 원문 함께 보기(번역기가 있는 앱에서만)
        self.both.setFocusPolicy(Qt.NoFocus)
        self.both.clicked.connect(lambda on: (subtransui.set_both(self.win, bool(on)), self.sync()))
        self.both.setVisible(subtransui.available())
        self._t(self.both.setText, "trans.both")
        self._t(self.both.setToolTip, "trans.both.d")
        v.addWidget(self.both)
        self.btn_open = self._button("subset.open", lambda: self.win.load_subtitle())
        v.addWidget(self.btn_open)
        v.addWidget(self._line())

        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.seg = QButtonGroup(self)
        for i, (key, pos) in enumerate((("subset.seg1", "first"), ("subset.seg2", "last"))):
            b = self._button(key, lambda s=bool(i): self._pick_second(s), "kindbtn")
            b.setProperty("seg", pos)
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.seg.addButton(b, i)
            seg.addWidget(b)
        v.addLayout(seg)

        self.delay = _Slider(-50, 50)
        self.delay.valueChanged.connect(lambda x: self._set_delay(x / 10))
        self.delay_spin = QDoubleSpinBox()
        self.delay_spin.setRange(-600, 600)
        self.delay_spin.setDecimals(1)
        self.delay_spin.setSingleStep(0.1)
        self.delay_spin.setFixedWidth(58)
        self.delay_spin.setKeyboardTracking(False)
        self.delay_spin.setFocusPolicy(Qt.ClickFocus)
        self.delay_spin.valueChanged.connect(self._set_delay)
        self.delay_spin.editingFinished.connect(lambda: self.win.canvas.setFocus())
        v.addLayout(self._row(self._label("subset.delay", width=56), self.delay, self.delay_spin,
                              self._reset_button(lambda: self._set_delay(0.0))))
        self.pos = _Slider(0, 90)
        self.pos.valueChanged.connect(self._set_pos)
        self.pos_val = QLabel()
        self.pos_val.setFixedWidth(40)
        v.addLayout(self._row(self._label("subset.pos", width=56), self.pos, self.pos_val,
                              self._reset_button(lambda: self._reset("sec_pos" if self.second else "pos"))))
        v.addWidget(self._line())

        self.scale = _Slider(50, 300)
        self.scale.valueChanged.connect(lambda x: self._set("scale", x / 100))
        self.scale_val = QLabel()
        self.scale_val.setFixedWidth(40)
        v.addLayout(self._row(self._label("subset.scale", width=56), self.scale, self.scale_val,
                              self._reset_button(lambda: self._reset("scale"))))
        self.font_box = _Combo()
        self.font_box.addItem("", "")
        for f in QFontDatabase.families():
            if not f.startswith((".", "@")):
                self.font_box.addItem(f, f)
        self.font_box.activated.connect(lambda i: self._set("font", self.font_box.itemData(i)))
        v.addLayout(self._row(self._label("subset.font", width=56), self.font_box,
                              self._reset_button(lambda: self._reset("font"))))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(*S.RANGES["size"])
        self.size_spin.setFixedWidth(58)
        self.size_spin.setKeyboardTracking(False)
        self.size_spin.setFocusPolicy(Qt.ClickFocus)
        self.size_spin.valueChanged.connect(lambda x: self._set("size", x))
        self.size_spin.editingFinished.connect(lambda: self.win.canvas.setFocus())
        v.addLayout(self._row(self._label("subset.size", width=56), self.size_spin, 1,
                              self._reset_button(lambda: self._reset("size"))))
        v.addLayout(self._swatches("color", self._label("subset.color", width=56),
                                   self._reset_button(lambda: self._reset("color"))))
        self.outline = _Slider(0, 80)
        self.outline.valueChanged.connect(lambda x: self._set("outline", x / 10))
        self.outline_val = QLabel()
        self.outline_val.setFixedWidth(40)
        v.addLayout(self._row(self._label("subset.outline", width=56), self.outline, self.outline_val,
                              self._reset_button(lambda: self._reset("outline", "outline_color"))))
        v.addLayout(self._swatches("outline_color"))
        self.shadow = QCheckBox()
        self.shadow.setFocusPolicy(Qt.NoFocus)
        self.shadow.clicked.connect(lambda on: self._set("shadow", bool(on)))
        self._t(self.shadow.setText, "subset.show")
        v.addLayout(self._row(self._label("subset.shadow", width=56), self.shadow, 1,
                              self._reset_button(lambda: self._reset("shadow", "shadow_color"))))
        v.addLayout(self._swatches("shadow_color"))
        v.addWidget(self._line())
        self.ass = QCheckBox()
        self.ass.setFocusPolicy(Qt.NoFocus)
        self.ass.clicked.connect(lambda on: self._set("ass_force", bool(on)))
        self._t(self.ass.setText, "subset.ass")
        self._t(self.ass.setToolTip, "subset.ass.d")
        v.addWidget(self.ass)
        self.btn_reset = self._button("subset.reset_all", lambda: submenu.reset(self.win))
        v.addWidget(self.btn_reset)
        v.addStretch(1)

    def retranslate(self):
        self._lang = language()
        for setter, key in self._texts:
            setter(tr(key))
        self.font_box.setItemText(0, tr("subset.font_default"))

    # ---------------- 값 → 화면 ----------------
    def _player(self):
        return self.win.canvas.player(self.win.canvas.active_slot)

    def _video(self):
        p = self._player()
        return p.subs.video if p is not None else None

    def sync(self):
        """지금 설정·선택 칸의 트랙을 화면에(바뀐 게 있을 때만)"""
        p, video = self._player(), self._video()
        tracks = p.tracks("sub") if video is not None else []
        delay = S.delay_for(video, self.second) if video is not None else 0.0
        both = subtransui.both_on(self.win)
        key = (str(video), str(tracks), tuple(S.PREFS.items()), delay, self.second, language(), both)
        if key == self._key:
            return
        self._key = key
        if self._lang != language():
            self.retranslate()
        self.lbl_none.setVisible(not tracks)
        self.both.setChecked(both)
        chosen = [next((t for t in tracks if t[k]), None) for k in ("selected", "secondary")]
        for i, (c, box) in enumerate(zip(self.chk, self.combo)):
            box.blockSignals(True)
            box.clear()
            box.addItem(tr("track.off"), None)
            for t in tracks:
                label = "  ".join(x for x in (str(t["id"]), t["lang"], disp(t["title"])) if x)
                box.addItem(label, t["id"])
                box.setItemData(box.count() - 1, label, Qt.ToolTipRole)
            box.setCurrentIndex(max(0, box.findData(chosen[i]["id"] if chosen[i] else None)))
            box.blockSignals(False)
            usable = bool(tracks) if i == 0 else len(tracks) > 1 or chosen[1] is not None
            box.setEnabled(usable)
            c.setEnabled(usable)
            c.setChecked(S.PREFS["on"] and chosen[i] is not None)
        for w in (self.delay, self.delay_spin):
            w.setEnabled(video is not None)
        for w, val in ((self.delay, round(delay * 10)), (self.delay_spin, delay),
                       (self.pos, S.PREFS["sec_pos"] if self.second else 100 - S.PREFS["pos"]),
                       (self.scale, round(S.PREFS["scale"] * 100)), (self.size_spin, S.PREFS["size"]),
                       (self.outline, round(S.PREFS["outline"] * 10))):
            w.blockSignals(True)
            if w is self.pos:
                w.setRange(0, 40 if self.second else 90)
            w.setValue(val)
            w.blockSignals(False)
            w.update()
        self.pos_val.setText(str(self.pos.value()))
        self.scale_val.setText(f"{round(S.PREFS['scale'] * 100)}%")
        self.outline_val.setText(f"{S.PREFS['outline']:.1f}")
        self.font_box.setCurrentIndex(max(0, self.font_box.findData(S.PREFS["font"])))
        self.shadow.setChecked(S.PREFS["shadow"])
        self.ass.setChecked(S.PREFS["ass_force"])
        for pref, items in self.swatches.items():
            cur = S.PREFS[pref].upper()
            for c, b in items:
                on = c.upper() == cur
                b.setStyleSheet(f"QToolButton{{background:{_qcolor(c).name()};border-radius:10px;"
                                f"border:2px solid {theme.ACCENT if on else theme.FG_OFF};}}")
            custom = cur not in [c for c, _ in items]
            self.other_color[pref].setStyleSheet(
                f"min-height:0;border:2px solid {theme.ACCENT};background:{_qcolor(cur).name()};" if custom else "min-height:0;")

    # ---------------- 화면 → 값 ----------------
    def _done(self):
        submenu.changed(self.win)
        self.sync()

    def _set(self, key: str, value):
        S.PREFS[key] = round(value, 2) if isinstance(value, float) else value
        self._done()

    def _reset(self, *keys: str):
        S.PREFS.update({k: S.DEFAULTS[k] for k in keys})
        self._done()

    def _set_delay(self, sec: float):
        video = self._video()
        if video is not None:
            S.set_delay(video, sec, self.second)
            self._done()

    def _set_pos(self, v: int):
        self._set("sec_pos" if self.second else "pos", v if self.second else 100 - v)

    def _pick_second(self, second: bool):
        self.second = second
        self.sync()

    def _ids(self) -> tuple:
        tracks = self._player().tracks("sub")
        return tracks, [next((t["id"] for t in tracks if t[k]), None) for k in ("selected", "secondary")]

    def _choose(self, second: bool, tid):
        """한쪽 자막을 tid(None = 끔)로. 다른 쪽이 같은 트랙이면 비운다."""
        p = self._player()
        _tracks, ids = self._ids()
        ids[second] = tid
        if tid is not None and ids[not second] == tid:
            ids[not second] = None
        if tid is None and ids == [None, None]:
            submenu.set_on(self.win, False)        # 둘 다 끄는 것은 「자막 끔」(다음 영상에도 기억)
        else:
            if tid is not None:
                S.PREFS["on"] = True
            p.select_pair(*ids)
            submenu.changed(self.win)
        self._key = None
        self.sync()

    def _track_picked(self, second: bool):
        if self._video() is not None:
            self._choose(second, self.combo[second].currentData())

    def _track_toggled(self, second: bool, on: bool):
        if self._video() is None:
            return
        tracks, ids = self._ids()
        if not on:
            self._choose(second, None)
            return
        tid = ids[second]
        if tid is None:       # 다른 쪽이 안 쓰는 첫 트랙
            tid = next((t["id"] for t in tracks if t["id"] != ids[not second]), None)
        if tid is None and not second and tracks:
            tid = tracks[0]["id"]
        if tid is not None:
            S.PREFS["on"] = True
            self._choose(second, tid)
        else:
            self._key = None
            self.sync()

    def pick_color(self, pref: str):
        c = QColorDialog.getColor(_qcolor(S.PREFS[pref]), self.win, tr("subset.other_color"), QColorDialog.ShowAlphaChannel)
        if c.isValid():
            self._set(pref, c.name(QColor.HexArgb).upper())

    # ---------------- 위치·열기·닫기 ----------------
    def place(self):
        c = self.win.canvas
        w, h = min(WIDTH, c.width()), c.height()
        if self.win._floating:     # 전체 화면·간략히 보기: 아래에 겹쳐 뜨는 조작 막대 위까지만
            h -= self.win.controls.sizeHint().height()
        zones = self.win.overlay._subtitle_zones()
        if zones and c.width() < 2 * WIDTH:     # 좁은 창: 가운데의 자막 위까지만(안쪽은 스크롤)
            h = max(min(h, 140), min(h, int(zones[0][0]) - 4))
        self.setGeometry(c.width() - w, 0, w, max(80, h))
        self.win.overlay.right_inset = w if self.isVisible() else 0
        self.raise_()
        self.win.overlay.update()

    def open_panel(self):
        self.retranslate()
        self._key = None
        self.show()
        self.sync()
        self.place()

    def close_panel(self):
        self.hide()
        self.win.overlay.right_inset = 0
        self.win.overlay.update()
        self.win.canvas.setFocus()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Resize and self.isVisible():
            QTimer.singleShot(0, self.place)       # 메인 창이 겹침 표시를 올린 뒤에 다시 그 위로
        return False

    # 패널 위의 마우스·휠이 영상(확대·이동·음량·더블클릭 복귀)으로 넘어가지 않게
    def mousePressEvent(self, e):
        e.accept()

    mouseReleaseEvent = mouseMoveEvent = mouseDoubleClickEvent = wheelEvent = mousePressEvent
