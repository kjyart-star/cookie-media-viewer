"""상태줄 배치: 창이 좁아도 글 칸이 겹치지 않는다.
다 들어가면 QHBoxLayout 과 같다(칸마다 잡아 둔 폭). 모자라면 잡아 둔 빈 폭부터 접고, 덜 중요한 칸부터
줄임표로 줄이거나 감춘다. 배율·해상도·프레임 번호는 줄이지 않는다(폭은 minimumWidth, 자리가 안 움직인다)."""
from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel


class StatusLabel(QLabel):
    """좁으면 줄임표로 보이는 칸(text() 는 원래 글 그대로).

    reserve: 넉넉할 때 잡아 두는 폭. steps: 모자랄 때 줄이는 단계 (순번, 가장 좁은 폭, 그보다 좁아지면 감추는가).
    가장 좁은 폭이 None 이면 줄이지 않고 통째로 감춘다. steps 가 없으면 늘 그대로."""

    def __init__(self, reserve: int = 0, steps=()):
        super().__init__("")
        self.setTextFormat(Qt.PlainText)
        self._reserve, self.steps = reserve, tuple(steps)

    @property
    def reserve(self) -> int:
        return self._reserve

    @reserve.setter
    def reserve(self, w: int):
        if w != self._reserve:
            self._reserve = w
            self.updateGeometry()

    def shown_text(self) -> str:
        return self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.contentsRect().width())

    def paintEvent(self, e):
        shown = self.shown_text()
        if shown == self.text():
            super().paintEvent(e)
            return
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(self.contentsRect(), int(self.alignment()), shown)


class StatusLayout(QHBoxLayout):
    STRETCH = "st_msg"      # 남는 폭을 갖는 칸(objectName)

    def minimumSize(self) -> QSize:      # 접을 수 있는 칸은 창의 최소 폭을 늘리지 않는다
        m = self.contentsMargins()
        ws = [w.minimumWidth() for w in self._shown() if not w.steps]
        return QSize(m.left() + m.right() + sum(ws) + self.spacing() * max(0, len(ws) - 1), super().minimumSize().height())

    def _shown(self) -> list:
        return [w for w in (self.itemAt(i).widget() for i in range(self.count())) if not w.isHidden()]

    def setGeometry(self, rect: QRect):
        labels, gap = self._shown(), self.spacing()
        r = rect.marginsRemoved(self.contentsMargins())
        text = {w: w.sizeHint().width() if w.text() else 0 for w in labels}
        want = {w: max(text[w], w.reserve, w.minimumWidth()) for w in labels}

        def total(fits=False):
            ws = [want[w] for w in labels if fits or want[w]]
            return sum(ws) + gap * max(0, len(ws) - 1)

        fits = total(True) <= r.width()
        if not fits:
            for w in labels:
                if w.steps:
                    want[w] = text[w]                  # 잡아 둔 빈 폭부터
            for _rank, w, floor, hide in sorted(((s[0], w, s[1], s[2]) for w in labels for s in w.steps), key=lambda s: s[0]):
                over = total() - r.width()
                if over <= 0:
                    break
                floor = want[w] if floor is None else floor
                if want[w] - over >= floor:
                    want[w] -= over
                else:
                    want[w] = 0 if hide else min(want[w], floor)
        spare = max(0, r.width() - total(fits))
        x = r.left()
        for w in labels:
            width = want[w] + (spare if w.objectName() == self.STRETCH else 0)
            w.setGeometry(x, r.top(), width, r.height())
            if width or fits:
                x += width + gap
