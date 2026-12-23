"""보드 항목 크게 보기 팝업: 보드 위에 겹쳐 뜨는 창 없는 덮개.

- 원본 해상도(한 변 최대 4096)를 화면에 맞춰 보여 주고, 휠로 커서 기준 확대·축소, 끌어서 이동한다.
- Esc · 그림 바깥 클릭 · 다시 더블클릭으로 닫고, ←/→ 로 보드의 이전/다음 항목(읽는 순서, 끝에서 처음으로)으로 넘어간다.
- 영상·시퀀스는 대표 스틸 한 장을 보여 주고 「뷰어로 열기」 단추를 둔다(재생은 뷰어에서).
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QToolButton, QWidget

from . import theme
from .i18n import tr

ZREL_MIN, ZREL_MAX = 0.2, 40.0       # 화면 맞춤 대비 배율 범위
CLICK_SLOP = 4                       # 이만큼 안 움직이고 뗐으면 클릭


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
        self._press = None               # (누른 위치, 그때의 pan, 움직였나)
        self.b_viewer = QToolButton(self)
        self.b_viewer.setObjectName("textbtn")
        self.b_viewer.setFocusPolicy(Qt.NoFocus)
        self.b_viewer.setFixedHeight(26)
        self.b_viewer.clicked.connect(self._to_viewer)
        board.loader.done.connect(self._loaded)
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
        b = self.board
        b.scene.clearSelection()
        item.setSelected(True)
        self.update()

    def step(self, d: int):
        if not self.order or self.item is None:
            return
        i = self.order.index(self.item) if self.item in self.order else 0
        self.show_item(self.order[(i + d) % len(self.order)])

    def close_popup(self):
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
        z = max(ZREL_MIN, min(ZREL_MAX, z))
        if self.item is None or abs(z - self.zrel) < 1e-9:
            return
        a = anchor if anchor is not None else QPointF(self.width() / 2, self.height() / 2)
        r = self.image_rect()
        k = z / self.zrel
        # 커서 아래의 그림 점이 그대로 있게 pan 을 보정
        self.pan = self.pan + (a - r.center()) * (1 - k)
        self.zrel = z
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
        if it.kind in ("video", "seq"):
            info += "  ·  " + tr("board.popup.still")
        p.drawText(QRectF(0, self.height() - 52, self.width(), 20), Qt.AlignCenter, info)
        p.setPen(QColor(255, 255, 255, 110))
        p.drawText(QRectF(0, self.height() - 30, self.width(), 20), Qt.AlignCenter, tr("board.popup.hint"))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.b_viewer.adjustSize()
        self.b_viewer.move(self.width() - self.b_viewer.width() - 14, 12)

    # ---- 입력 ----
    def wheelEvent(self, e):
        dy = e.angleDelta().y() or e.pixelDelta().y()
        if dy:
            self.set_zrel(self.zrel * (1.0016 ** dy), e.position())
        e.accept()

    def mousePressEvent(self, e):
        self.setFocus()
        if e.button() == Qt.LeftButton:
            self._press = (e.position(), QPointF(self.pan), False)
        e.accept()

    def mouseMoveEvent(self, e):
        if self._press is not None and (e.buttons() & Qt.LeftButton):
            p0, pan0, moved = self._press
            d = e.position() - p0
            if moved or abs(d.x()) + abs(d.y()) > CLICK_SLOP:
                self._press = (p0, pan0, True)
                self.pan = pan0 + d
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
        e.accept()

    def mouseReleaseEvent(self, e):
        pr, self._press = self._press, None
        self.unsetCursor()
        if pr is not None and not pr[2] and e.button() == Qt.LeftButton and self.item is not None \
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
            self.update()
        else:
            e.ignore()
            return
        e.accept()
