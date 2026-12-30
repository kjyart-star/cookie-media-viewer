"""왼쪽 창(폴더 사이드바·파일 목록)을 한 번에 접고 펴는 손잡이.
보일 때는 왼쪽 창과 화면 사이 경계 막대 가운데에 ‹, 접혔을 때는 창 왼쪽 끝 가운데에 › 로 남는다.
누르면 접기/펴기, 끌면 그 자리의 막대를 끄는 것과 같다. 보드·전체 화면에서는 없다.
메인 창의 가운데 위젯 자식으로 스플리터 위에 겹쳐 그린다(화면 크기는 줄이지 않는다)."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QPolygonF, QWheelEvent
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

from . import actions as AC

HIT_W, HIT_H = 16, 56       # 누르는 영역
TAB_W, TAB_H = 11, 44       # 보이는 손잡이
MEMORY = "left_memory"      # 접기 직전에 켜져 있던 창("sidebar panel")


class PaneHandle(QWidget):
    def __init__(self, win, parent: QWidget):
        super().__init__(parent)
        self.win = win
        self._fs = False
        self._hover = False
        self._press: QPoint | None = None   # 누른 곳(전역)
        self._drag = False
        self._grip = None                   # 누름을 넘겨받은 스플리터 손잡이
        self.resize(HIT_W, HIT_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()
        self._bar = win.splitter.handle(2)  # 화면(stack) 바로 왼쪽 막대
        win.splitter.installEventFilter(self)
        self._bar.installEventFilter(self)

    # ---- 상태 ----
    def collapsed(self) -> bool:
        """지금 화면에서 보일 왼쪽 창이 하나도 없는가(썸네일 화면에는 사이드바만 있다)"""
        w = self.win
        return not (w.sidebar_want or (w.mode == "viewer" and w.panel_want))

    def toggle(self):
        w = self.win
        if w.mode == "board" or w._floating or w.isFullScreen():
            return
        if not self.collapsed():
            was = [n for n, on in (("sidebar", w.sidebar_want), ("panel", w.panel_want)) if on]
            w.cfg.setValue(MEMORY, " ".join(was))
            if w.sidebar_want:
                w.set_sidebar(False)
            if w.panel_want:
                w.set_panel(False)
        else:
            was = str(w.cfg.value(MEMORY, "") or "").split() or ["sidebar", "panel"]
            w.cfg.remove(MEMORY)
            if "panel" in was:
                w.set_panel(True)
            if "sidebar" in was or w.mode != "viewer":   # 썸네일 화면에서 눌렀는데 아무것도 안 나오면 안 된다
                w.set_sidebar(True)

    # ---- 자리 ----
    def sync(self, fullscreen: bool):
        self._fs = fullscreen
        self.place()

    def place(self):
        w = self.win
        if self._fs or w._floating or w.mode == "board":
            self.hide()
            return
        sp = w.splitter
        shown = not (w.browser.sidebar.isHidden() and w.panel.isHidden())
        x = max(0, self._bar.x() - 1) if shown else 0
        self.move(sp.pos() + QPoint(x, max(0, (sp.height() - HIT_H) // 2)))
        self.show()
        self.raise_()
        self.update()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            self.place()
        return False

    # ---- 그리기 ----
    def tab_rect(self) -> QRectF:
        return QRectF(1.0, (HIT_H - TAB_H) / 2, TAB_W, TAB_H)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.tab_rect()
        hi = self._hover
        p.setPen(QPen(QColor(255, 255, 255, 90 if hi else 30), 1))
        p.setBrush(QColor(72, 72, 72, 240) if hi else QColor(34, 34, 34, 150))
        p.drawRoundedRect(r, 5, 5)
        c = r.center()
        d = 1.0 if self.collapsed() else -1.0    # 접힘 ›, 보임 ‹
        p.setPen(QPen(QColor(255, 255, 255, 255 if hi else 120), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([c + QPointF(-2 * d, -4.5), c + QPointF(2 * d, 0), c + QPointF(-2 * d, 4.5)]))

    # ---- 마우스 ----
    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            QToolTip.showText(e.globalPos(), AC.tip("left_panes_toggle"), self)
            return True
        return super().event(e)

    def _to_bar(self, e):
        g = e.globalPosition()
        QApplication.sendEvent(self._grip, QMouseEvent(e.type(), QPointF(self._grip.mapFromGlobal(g.toPoint())), g,
                                                       e.button(), e.buttons(), e.modifiers()))

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self._press, self._drag = e.globalPosition().toPoint(), False
        self._grip = None if self._bar.isHidden() or self.collapsed() else self._bar
        if self._grip:
            self._to_bar(e)

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        if not self._drag and (e.globalPosition().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._drag = True
        if self._grip:
            self._to_bar(e)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self._press is None:
            return
        self._press = None
        if self._grip:
            self._to_bar(e)
            self._grip = None
        if not self._drag and self.rect().contains(e.position().toPoint()):
            self.toggle()

    def wheelEvent(self, e):
        """휠은 손잡이 아래 것(그림·목록)이 받은 것처럼 넘긴다"""
        box = self.parentWidget()
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        under = box.childAt(self.mapToParent(e.position().toPoint()))
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        if under is not None:
            QApplication.sendEvent(under, QWheelEvent(QPointF(under.mapFromGlobal(e.globalPosition().toPoint())), e.globalPosition(),
                                                      e.pixelDelta(), e.angleDelta(), e.buttons(), e.modifiers(), e.phase(),
                                                      e.inverted()))
        e.accept()
