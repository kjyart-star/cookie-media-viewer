"""보드 항목 크게 보기 팝업: 보드 위에 겹쳐 뜨는 창 없는 덮개.

- 원본 해상도(한 변 최대 4096)를 화면에 맞춰 보여 주고, 휠로 커서 기준 확대·축소, 끌어서 이동한다.
- Esc · 그림 바깥 클릭 · 다시 더블클릭으로 닫고, ←/→ 로 보드의 이전/다음 항목(읽는 순서, 끝에서 처음으로)으로 넘어간다.
- 영상은 열자마자 팝업 안에서 재생한다(뷰어와 같은 Canvas·Player. Space 재생/정지, 닫거나 다른 항목으로 넘기면 정지·자원 해제).
- 시퀀스는 대표 스틸 한 장을 보여 주고, 영상·시퀀스 모두 「뷰어로 열기」 단추를 둔다.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QToolButton, QWidget

from ..canvas import Canvas
from . import theme
from .board_draw import UNIT, paint_strokes
from .i18n import tr

ZREL_MIN, ZREL_MAX = 0.2, 40.0       # 화면 맞춤 대비 배율 범위
ZREL_MAX_VIDEO = 3.0                 # 재생 중인 영상은 캔버스가 그림 크기만큼 커지므로 확대 상한을 낮게
CLICK_SLOP = 4                       # 이만큼 안 움직이고 뗐으면 클릭


class _InkOverlay(QWidget):
    """팝업의 그림 자리에 항목의 획을 겹쳐 그린다(보기 전용). 뒤집기·회전 없이 팝업의 그림과 같은 방향."""

    def __init__(self, popup):
        super().__init__(popup)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _e):
        pop = self.parentWidget()
        it = pop.item
        if it is None or not it.strokes:
            return
        r = pop.image_rect()
        p = QPainter(self)
        p.translate(r.center())
        p.scale(r.height() / UNIT, r.height() / UNIT)
        paint_strokes(p, it.strokes)


class BoardPopup(QWidget):
    def __init__(self, board):
        super().__init__(board)
        self.board = board
        self.setObjectName("boardpopup")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_NoMousePropagation, True)
        self.item = None
        self.order: list = []
        self.zrel = 1.0                  # 화면 맞춤 대비 배율
        self.pan = QPointF(0, 0)         # 맞춤 위치에서 옮긴 만큼(화면 px)
        self._press = None               # (마지막 위치, 움직였나)
        self.vid: Canvas | None = None   # 영상 항목을 재생 중인 캔버스(그림 자리에 겹침, 마우스는 팝업이 받음)
        self._vid_started = False
        self.b_viewer = QToolButton(self)
        self.b_viewer.setObjectName("textbtn")
        self.b_viewer.setFocusPolicy(Qt.NoFocus)
        self.b_viewer.setFixedHeight(26)
        self.b_viewer.clicked.connect(self._to_viewer)
        board.loader.done.connect(self._loaded)
        self.ink = _InkOverlay(self)     # 항목에 붙은 획(영상 캔버스보다 위)
        self.hide()

    # ---- 열기·닫기·넘기기 ----
    def open_for(self, item):
        self.order = [i for i in self.board._ordered([i for i in self.board.items() if i.kind != "memo"])]
        self.setGeometry(self.board.rect())
        self.b_viewer.setText(tr("board.to_viewer"))
        self.show()
        self.raise_()
        self.show_item(item)
        self.setFocus()

    def show_item(self, item):
        self.item = item
        self.zrel, self.pan = 1.0, QPointF(0, 0)
        self.b_viewer.setVisible(item.kind in ("video", "seq"))
        self._start_video(item)
        self.ink.raise_()
        self.b_viewer.raise_()
        b = self.board
        b.scene.clearSelection()
        item.setSelected(True)
        self.update()

    def step(self, d: int):
        if not self.order or self.item is None:
            return
        i = self.order.index(self.item) if self.item in self.order else 0
        self.show_item(self.order[(i + d) % len(self.order)])

    # ---- 영상 재생(뷰어의 Canvas·Player 를 그대로 쓴다) ----
    def _start_video(self, item):
        self._stop_video()
        path = item.src.path
        if item.kind != "video" or item.missing or path is None or not path.exists():
            return
        c = Canvas(self)
        c.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        c.setFocusPolicy(Qt.NoFocus)
        c.slotsChanged.connect(self._vid_loaded)
        self.vid, self._vid_started = c, False
        self._place_video()
        c.show()
        c.load(0, path)

    def _vid_loaded(self):
        p = self.vid.player(0) if self.vid is not None else None
        if p is not None and not self._vid_started:
            self._vid_started = True
            p.set_loop(True)
            p.play()                     # 열자마자 자동 재생
            self.update()

    def _place_video(self):
        if self.vid is not None and self.item is not None:
            self.vid.setGeometry(self.image_rect().toRect())

    def _stop_video(self):
        c, self.vid = self.vid, None
        if c is not None:
            c.hide()
            c.shutdown()                 # mpv·GL 자원 해제(정지 포함)
            c.setParent(None)
            c.deleteLater()

    def toggle_play(self):
        p = self.vid.player(0) if self.vid is not None else None
        if p is not None:
            p.pause() if not p.paused else p.play()

    def close_popup(self):
        self._stop_video()
        if self.board.popup is self:
            self.board.popup = None
        try:
            self.board.loader.done.disconnect(self._loaded)
        except (RuntimeError, TypeError):
            pass
        self.hide()
        self.setParent(None)
        self.deleteLater()
        self.board.view.setFocus()

    def _to_viewer(self):
        it = self.item
        self.close_popup()
        if it is not None:
            self.board.open_in_viewer(it)

    def _loaded(self, key, _level, _img, _nat):
        if self.item is not None and key == self.item.src.key:
            self.update()

    # ---- 배치 ----
    def fit_scale(self) -> float:
        nw, nh = self.item.nat
        return min(self.width() * 0.92 / nw, (self.height() - 100) / nh)

    def image_rect(self) -> QRectF:
        nw, nh = self.item.nat
        s = self.fit_scale() * self.zrel
        w, h = nw * s, nh * s
        c = QPointF(self.width() / 2, (self.height() - 60) / 2 + 10) + self.pan
        return QRectF(c.x() - w / 2, c.y() - h / 2, w, h)

    def set_zrel(self, z: float, anchor: QPointF | None = None):
        z = max(ZREL_MIN, min(ZREL_MAX_VIDEO if self.vid is not None else ZREL_MAX, z))
        if self.item is None or abs(z - self.zrel) < 1e-9:
            return
        a = anchor if anchor is not None else QPointF(self.width() / 2, self.height() / 2)
        r = self.image_rect()
        k = z / self.zrel
        # 커서 아래의 그림 점이 그대로 있게 pan 을 보정
        self.pan = self.pan + (a - r.center()) * (1 - k)
        self.zrel = z
        self._place_video()
        self.update()

    # ---- 그리기 ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(8, 8, 10, 232))
        it = self.item
        if it is None:
            return
        r = self.image_rect()
        pm = None
        if not it.missing:
            dpr = self.devicePixelRatioF()
            need = max(r.width(), r.height()) * dpr
            want = self.board.level_for_need(it, need)
            pm, exact = self.board.cache.best(it.src.key, want)
            if not exact and not self.board._failed(it.src.key):
                self.board.loader.request(it.src, want)
        if pm is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform, r.width() < pm.width() * 1.5)
            p.drawPixmap(r, pm, QRectF(pm.rect()))
        else:
            p.fillRect(r, QColor("#222226"))
            p.setPen(QColor(theme.FG_DIM))
            p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, tr("board.missing") if it.missing else it.name)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        # 아래 안내 줄
        f = QFont(p.font())
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 190))
        idx = (self.order.index(it) + 1) if it in self.order else 1
        nw, nh = it.nat
        info = f"{it.name}  ·  {nw}×{nh}  ·  {round(self.fit_scale() * self.zrel * 100)}%  ·  {idx}/{len(self.order)}"
        if it.kind in ("video", "seq") and self.vid is None:
            info += "  ·  " + tr("board.popup.still")
        p.drawText(QRectF(0, self.height() - 52, self.width(), 20), Qt.AlignCenter, info)
        p.setPen(QColor(255, 255, 255, 110))
        p.drawText(QRectF(0, self.height() - 30, self.width(), 20), Qt.AlignCenter, tr("board.popup.hint_video" if self.vid is not None else "board.popup.hint"))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.ink.setGeometry(self.rect())
        self.b_viewer.adjustSize()
        self.b_viewer.move(self.width() - self.b_viewer.width() - 14, 12)
        self._place_video()

    # ---- 입력 ----
    def wheelEvent(self, e):
        dy = e.angleDelta().y() or e.pixelDelta().y()
        if dy:
            self.set_zrel(self.zrel * (1.0016 ** dy), e.position())
        e.accept()

    def mousePressEvent(self, e):
        self.setFocus()
        if e.button() in (Qt.LeftButton, Qt.MiddleButton):
            self._press = (e.position(), False)
        e.accept()

    def mouseMoveEvent(self, e):
        if self._press is not None and (e.buttons() & (Qt.LeftButton | Qt.MiddleButton)):
            last, moved = self._press
            d = e.position() - last
            if moved or abs(d.x()) + abs(d.y()) > CLICK_SLOP:
                self._press = (e.position(), True)
                self.pan = self.pan + d         # 조금씩 더한다: 가운데 버튼을 누른 채 휠이 돌아 배율이 바뀌어도 튀지 않게
                self.setCursor(Qt.ClosedHandCursor)
                self._place_video()
                self.update()
        e.accept()

    def mouseReleaseEvent(self, e):
        pr, self._press = self._press, None
        self.unsetCursor()
        if pr is not None and not pr[1] and e.button() == Qt.LeftButton and self.item is not None \
                and not self.image_rect().contains(e.position()):
            self.close_popup()          # 그림 바깥 클릭
        e.accept()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.close_popup()          # 다시 더블클릭
        e.accept()

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self.close_popup()
        elif k in (Qt.Key_Right, Qt.Key_Down, Qt.Key_PageDown):
            self.step(1)
        elif k in (Qt.Key_Left, Qt.Key_Up, Qt.Key_PageUp):
            self.step(-1)
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.set_zrel(self.zrel * 1.25)
        elif k == Qt.Key_Minus:
            self.set_zrel(self.zrel / 1.25)
        elif k == Qt.Key_0:
            self.zrel, self.pan = 1.0, QPointF(0, 0)
            self._place_video()
            self.update()
        elif k == Qt.Key_Space:
            self.toggle_play()
        else:
            e.ignore()
            return
        e.accept()
