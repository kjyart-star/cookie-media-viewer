"""「간략히 보기」: 막대·패널을 모두 숨기고 창을 영상에 맞춘다. 조작 막대는 마우스를 올릴 때만 영상 위에 뜬다
(전체 화면의 떠 있는 막대를 같이 쓴다: main_window 의 _fs_activity·_fs_idle·_fs_place).
끄면 창 크기·위치·왼쪽 창·확대 상태가 켜기 직전 그대로다. 앱은 늘 보통 화면으로 시작한다.

창 틀: 맥(cocoa)은 제목 줄을 투명하게 하고 내용을 창 전체로 넓힌다(둥근 모서리·창 단추·비율 고정 크기 조절이 맥 것 그대로).
그 밖은 테두리 없는 창으로 하고 가장자리 끌기(비율 유지)를 여기서 한다.
"""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from ..canvas import View
from ..media import classify
from . import macfs
from .actions import KM
from .i18n import tr

MIN_W, MIN_H = 320, 180     # 이보다 작아지지 않는다(막대의 재생·음량·끝내기·전체 화면이 들어가는 크기)
HINT_MS = 3000              # 켠 직후 막대와 「Esc 로 끝내기」를 보이는 시간
EDGE = 8                    # 테두리 없는 창의 크기 조절 가장자리
GRID = {"side": (2, 1), "stack": (1, 2), "quad": (2, 2)}     # 비교 배치: 창 = 칸 수만큼의 영상


class CompactView(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.saved: dict | None = None
        self._follow_timer = QTimer(self)     # 파일을 넘기거나 배치·회전이 바뀌면 창 비율을 따라 맞춘다
        self._follow_timer.setInterval(100)
        self._follow_timer.timeout.connect(self.follow)
        self._aspect = 16 / 9
        self._area = 0.0                      # 사용자가 정한 크기(넓이): 비율이 바뀌어도 이만 하게
        self._center = QPointF()
        self._last = QRect()
        self._grab = None                     # 가장자리 끌기: (edges, 누른 전역 좌표, 창 사각형)
        self._cursor_on = None

    @property
    def on(self) -> bool:
        return self.saved is not None

    @staticmethod
    def cocoa() -> bool:
        return QGuiApplication.platformName() == "cocoa"

    # ---- 켤 수 있는가 ----
    def _slot(self) -> int | None:
        """그림이 있는 칸(선택 칸 먼저). 소리 파일은 표지 그림이 있어도 아니다."""
        c = self.win.canvas
        for i in [c.active_slot, *range(len(c.players()))]:
            p = c.player(i)
            if p is not None and p.has_media and not (isinstance(p.source, Path) and classify(p.source) == "audio"):
                return i
        return None

    def can(self) -> bool:
        w = self.win
        return w.mode == "viewer" and w.model_path is None and self._slot() is not None

    def sync(self):
        """메뉴·단추의 흐림(_tick 에서)"""
        ok = self.on or self.can()
        self.win.qact["compact_view"].setEnabled(ok)
        self.win.qact["compact_view"].setChecked(self.on)
        self.win.controls.b_compact.setEnabled(ok)

    def toggle(self):
        self.leave() if self.on else self.enter()

    # ---- 크기 ----
    def _shape(self):
        """(영상 비율, 칸 열, 칸 행). 그림이 없으면 None"""
        i = self._slot()
        if i is None:
            return None
        c = self.win.canvas
        s = c._ready_slot(i)
        w, h = c._osize(s) if s else c.player(i).size
        if not w or not h:
            return None
        cols, rows = GRID.get(c.layout, (1, 1))
        return w / h, cols, rows

    def window_aspect(self) -> float | None:
        sh = self._shape()
        return None if sh is None else sh[0] * sh[1] / sh[2]

    def _shown_rect(self) -> QRect:
        """지금 화면에 보이는 영상(비교면 나뉜 전체)의 전역 사각형: 켤 때 영상이 그 자리에 남게"""
        a, cols, rows = self._shape()
        c = self.win.canvas
        cw, ch = c.width() / cols, c.height() / rows
        vw = min(cw, ch * a)
        w, h = vw * cols, vw / a * rows
        mid = self.win.geometry().topLeft() + c.mapTo(self.win, QPoint(c.width() // 2, c.height() // 2))
        return QRect(round(mid.x() - w / 2), round(mid.y() - h / 2), round(w), round(h))

    def _screen_area(self) -> QRect:
        return (self.win.screen() or QApplication.primaryScreen()).availableGeometry()

    def _size(self, aspect: float, area: float) -> tuple[int, int]:
        """넓이 area 안팎의 aspect 크기: 최소 크기보다 작지 않고 화면보다 크지 않게(비율 유지)"""
        av = self._screen_area()
        w = math.sqrt(area * aspect)
        h = w / aspect
        k = max(1.0, MIN_W / w, MIN_H / h)
        k = min(k, av.width() / w, av.height() / h)
        return round(w * k), round(h * k)

    def _place(self, aspect: float):
        """_center 를 가운데로 _area 만 하게. 화면 밖으로는 나가지 않는다."""
        av = self._screen_area()
        w, h = self._size(aspect, self._area)
        x = max(av.left(), min(round(self._center.x() - w / 2), av.left() + av.width() - w))
        y = max(av.top(), min(round(self._center.y() - h / 2), av.top() + av.height() - h))
        self._aspect = aspect
        if self.cocoa():
            macfs.set_content_aspect(self.win, w, h)
        self.win.setGeometry(x, y, w, h)
        self._last = self.win.geometry()

    def follow(self):
        w = self.win
        if not self.on or w.isFullScreen() or w.isMinimized() or self._grab:
            return
        g = w.geometry()
        if g != self._last:     # 사용자가 옮기거나 크기를 바꿨다
            if g.size() != self._last.size():
                self._area = g.width() * g.height()
            self._center = QPointF(g.x() + g.width() / 2, g.y() + g.height() / 2)
            self._last = g
        a = self.window_aspect()
        if a is not None and abs(a - self._aspect) > 1e-3:
            self._place(a)

    # ---- 켜기·끄기 ----
    def enter(self):
        w = self.win
        if self.on or not self.can():
            return
        if w.isFullScreen():
            w.toggle_fullscreen()
            if w.isFullScreen():     # 맥 네이티브·윈도우는 창 상태가 잠시 뒤에 바뀐다
                QTimer.singleShot(800, lambda: None if w.isFullScreen() else self.enter())
                return
        c = w.canvas
        shown = self._shown_rect()
        sizes, state_full, was_max = w.splitter.sizes(), w.saveGeometry(), w.isMaximized()
        if was_max:
            w.showNormal()
        hidden = [x for x in (w.menuBar(), w.modebar, w.browser.sidebar, w.panel, w.statusbar) if x.isVisible()]
        self.saved = {"state": w.saveGeometry(), "state_full": state_full, "geo": w.geometry(), "max": was_max,
                      "split": sizes, "ctl": w.controls.isVisible(), "min": w.minimumSize(),
                      "shown": [x.isVisible() for x in (w.browser.sidebar, w.panel)],
                      "views": [View(v.zoom, v.cx, v.cy) for v in c._views], "sources": self._sources()}
        for x in hidden:
            x.hide()
        w._root.removeWidget(w.controls)      # 레이아웃에서 빼 영상 위에 겹친다
        w.controls.hide()
        w.overlay.fullscreen = True           # 파일 이름표·칸 테두리 숨김
        w.pane_handle.hide()
        c.set_letterbox_black(True)
        for x in (w.centralWidget(), w.splitter, w.stack):
            x.setMinimumSize(1, 1)            # 숨은 화면(썸네일)의 최소 크기가 창을 붙잡지 않게
        w.setMinimumSize(MIN_W, MIN_H)
        self._area = shown.width() * shown.height()
        self._center = QPointF(shown.x() + shown.width() / 2, shown.y() + shown.height() / 2)
        self._chrome(True)
        self._place(self.window_aspect())
        c.fit()
        self._float(HINT_MS)
        self._follow_timer.start()
        key = KM.first_key("exit_fullscreen")
        w.overlay.show_osd("compact_exit", tr("osd.compact", key=key) if key else tr("osd.compact_nokey"), force=True, ms=HINT_MS)

    def _float(self, ms: int):
        """떠 있는 막대: 앱 전체 이벤트를 보고, 지금 한 번 보인다"""
        w = self.win
        w.controls.set_compact(True)
        QApplication.instance().installEventFilter(w)
        w._fs_gpos = None
        w._fs_show_controls()
        w._fs_timer.start(ms)
        w.activateWindow()      # 창 틀을 바꾸면 맥이 키 입력 대상을 떼어 낸다
        w.canvas.setFocus()

    def leave(self):
        w = self.win
        if not self.on:
            return
        if w._fs_on or w.isFullScreen():
            w.toggle_fullscreen()
        self._follow_timer.stop()
        self._end_grab()
        w._fs_timer.stop()
        QApplication.instance().removeEventFilter(w)
        self._chrome(False)
        sv, self.saved = self.saved, None
        c = w.canvas
        w.overlay.hide_osd()
        w.overlay.fullscreen = False
        c.set_letterbox_black(False)
        w.controls.set_compact(False)
        w._root.insertWidget(2, w.controls)
        w.controls.setVisible(sv["ctl"] and w.mode == "viewer" and w.model_path is None)
        for x in (w.centralWidget(), w.splitter, w.stack):
            x.setMinimumSize(0, 0)
        w.setMinimumSize(sv["min"])
        w.menuBar().show()
        w.modebar.show()
        w.statusbar.show()
        w.panel.setVisible(w.panel_want and w.mode == "viewer")
        w.restoreGeometry(sv["state"])
        w.setGeometry(sv["geo"])
        if sv["max"]:
            w.showMaximized()
        w._layout_split(fullscreen=False)

        def settle():     # 창 크기가 자리 잡은 뒤에 왼쪽 창 폭을 다시
            if not self.on and [not x.isHidden() for x in (w.browser.sidebar, w.panel)] == sv["shown"]:
                w.splitter.setSizes(sv["split"])
                w.pane_handle.place()
        settle()
        QTimer.singleShot(0, settle)
        if self._sources() == sv["sources"]:
            c._views = sv["views"]
            c.viewChanged.emit()
        c.update()
        w.overlay.update()
        self.sync()
        w._lift_subs()
        w.activateWindow()
        w._focus_viewer()
        if self.cocoa():     # 창 크기를 되돌린 다음 이벤트에서 키 입력 대상이 또 떨어진다
            QTimer.singleShot(50, w, lambda: macfs.focus_view(w))

    def _sources(self) -> list:
        return [None if p is None else p.source for p in self.win.canvas.players()]

    # ---- 창 틀 ----
    def _chrome(self, on: bool):
        w = self.win
        if self.cocoa():
            for x in (w, w.centralWidget()):     # 투명한 제목 줄 자리에도 영상을
                x.setAttribute(Qt.WA_ContentsMarginsRespectsSafeArea, not on)
            macfs.set_compact_chrome(w, on)
            if on:
                macfs.set_content_aspect(w, w.width(), w.height())
        else:
            w.windowHandle().setFlag(Qt.FramelessWindowHint, on)

    def apply_chrome(self):
        """창 플래그를 바꾸면(항상 위) Qt 가 맥 창 모양을 되돌린다 -> 다시"""
        if self.on and not self.win._fs_on:
            self._chrome(True)
            self.traffic(self.win.controls.isVisible())
            self.win.activateWindow()

    def traffic(self, visible: bool):
        """맥 창 단추(닫기 등)는 막대와 함께 보였다 숨는다"""
        if self.cocoa():
            macfs.set_traffic_lights(self.win, visible)

    # ---- 전체 화면을 겹쳐 쓸 때 ----
    def suspend(self):
        """전체 화면에 들어간다: 보통 전체 화면 막대·여백으로"""
        self._end_grab()
        self.traffic(True)
        if self.cocoa():
            for x in (self.win, self.win.centralWidget()):
                x.setAttribute(Qt.WA_ContentsMarginsRespectsSafeArea, True)
        self.win.controls.set_compact(False)

    def resume(self):
        """전체 화면에서 돌아왔다"""
        self.win.overlay.fullscreen = True
        self.win.canvas.set_letterbox_black(True)
        self._chrome(True)
        self._float(self.win.FS_IDLE_MS)

    # ---- 테두리 없는 창의 가장자리 끌기(맥은 창이 직접 한다) ----
    def _edges(self, g: QPoint) -> Qt.Edge:
        r = self.win.geometry()
        e = Qt.Edge(0)
        if g.x() - r.left() < EDGE:
            e |= Qt.LeftEdge
        elif r.right() - g.x() < EDGE:
            e |= Qt.RightEdge
        if g.y() - r.top() < EDGE:
            e |= Qt.TopEdge
        elif r.bottom() - g.y() < EDGE:
            e |= Qt.BottomEdge
        return e

    def _end_grab(self):
        self._grab = None
        if self._cursor_on is not None:
            self._cursor_on.unsetCursor()
            self._cursor_on = None

    def resize_to(self, edges, start: QRect, dx: int, dy: int):
        """start 에서 edges 를 (dx, dy) 끈 결과. 비율을 지키고 반대쪽 변은 그대로."""
        a = self.window_aspect() or self._aspect
        gx = -dx if edges & Qt.LeftEdge else dx if edges & Qt.RightEdge else None
        gy = -dy if edges & Qt.TopEdge else dy if edges & Qt.BottomEdge else None
        wx = None if gx is None else start.width() + gx
        wy = None if gy is None else (start.height() + gy) * a
        want = max(1.0, max(v for v in (wx, wy) if v is not None))
        w, h = self._size(a, want * want / a)
        x = start.x() + start.width() - w if edges & Qt.LeftEdge else start.x()
        y = start.y() + start.height() - h if edges & Qt.TopEdge else start.y()
        self.win.setGeometry(x, y, w, h)

    def resize_event(self, obj, ev) -> bool:
        if self.cocoa() or obj not in (self.win.canvas, self.win.controls):
            return False
        t = ev.type()
        if t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            g = ev.globalPosition().toPoint()
            e = self._edges(g)
            if e:
                self._grab = (e, g, self.win.geometry())
                return True
        elif t == QEvent.MouseMove:
            g = ev.globalPosition().toPoint()
            if self._grab:
                e, at, start = self._grab
                self.resize_to(e, start, g.x() - at.x(), g.y() - at.y())
                return True
            e = self._edges(g) if ev.buttons() == Qt.NoButton else Qt.Edge(0)
            if e:
                diag = e in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge)
                anti = e in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge)
                shape = (Qt.SizeFDiagCursor if diag else Qt.SizeBDiagCursor if anti
                         else Qt.SizeHorCursor if e & (Qt.LeftEdge | Qt.RightEdge) else Qt.SizeVerCursor)
                self._end_grab()
                obj.setCursor(shape)
                self._cursor_on = obj
                self.win._fs_activity()
                return True
            self._end_grab()
        elif t == QEvent.MouseButtonRelease and self._grab:
            self._end_grab()
            return True
        return False
