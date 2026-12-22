"""캔버스 위에 얹는 투명 표시층: 슬롯 라벨(파일명·해상도·오프셋), 선택 테두리, 빈 슬롯 안내, 드롭 대상 강조.
마우스는 통과시키고 캔버스 캡처(스크린샷)에는 들어가지 않는다."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..media import Sequence
from . import theme
from .entries import seq_label


class SlotOverlay(QWidget):
    def __init__(self, canvas, sync, parent=None):
        super().__init__(parent)
        self.canvas, self.sync = canvas, sync
        self.show_labels = True
        self.drop_slot: int | None = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAutoFillBackground(False)

    def set_drop_slot(self, slot):
        if slot != self.drop_slot:
            self.drop_slot = slot
            self.update()

    # ---- 라벨 글 ----
    def slot_text(self, i: int) -> str:
        p = self.canvas.player(i)
        if p is None or p.source is None:
            return ""
        name = seq_label(p.source) if isinstance(p.source, Sequence) else p.title
        w, h = p.size
        res = f"{w}×{h}" if w else ""
        off = self.sync.offsets[i]
        parts = [str(i + 1), name] + ([res] if res else []) + ([f"{off:+d}f"] if off else [])
        return "  ".join(parts)

    def _pill(self, p: QPainter, x: float, y: float, text: str, selected: bool, right=False, maxw=None):
        fm = p.fontMetrics()
        maxw = max(60, (maxw or 600) - 16)
        text = fm.elidedText(text, Qt.ElideMiddle, int(maxw - 14))
        w = fm.horizontalAdvance(text) + 14
        r = QRectF(x - w if right else x, y, w, fm.height() + 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(QColor(theme.ACCENT if selected else theme.FG))
        p.drawText(r, Qt.AlignCenter, text)

    def paintEvent(self, _e):
        cv = self.canvas
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        cells = cv.cell_rects()
        multi = len(cells) > 1 or cv.layout in ("wipe", "diff")
        empty_all = cv.slot_count == 0
        for a, b, rect in cells:
            if b >= 0:  # 와이프·차이
                self._paint_pair(p, a, b, rect, multi)
                continue
            has = cv.player(a) is not None
            if not has:
                p.setPen(QColor(theme.FG_OFF))
                msg = ("파일·폴더를 끌어다 놓거나  Ctrl+O" if empty_all else f"슬롯 {a + 1}  비어 있음")
                p.drawText(rect, Qt.AlignCenter, msg)
            if self.show_labels and has:
                self._pill(p, rect.left() + 8, rect.top() + 8, self.slot_text(a), a == cv.active_slot and multi,
                           maxw=rect.width())
            if multi and a == cv.active_slot:
                self._frame(p, rect, theme.ACCENT, 2)
            elif multi:
                self._frame(p, rect, theme.LINE, 1)
            if self.drop_slot == a:
                c = QColor(theme.ACCENT)
                c.setAlpha(60)
                p.fillRect(rect, c)
                self._frame(p, rect, theme.ACCENT, 3)
        p.end()

    def _paint_pair(self, p, a, b, rect, multi):
        cv = self.canvas
        vert = cv.wipe_vertical
        if cv.layout == "diff":
            if self.show_labels:
                t = f"차이  {a + 1} − {b + 1}"
                self._pill(p, rect.left() + 8, rect.top() + 8, t, False, maxw=rect.width())
                y = rect.top() + 34
                for i in (a, b):
                    if cv.player(i):
                        self._pill(p, rect.left() + 8, y, self.slot_text(i), i == cv.active_slot, maxw=rect.width())
                        y += 28
            return
        pos = cv.wipe_pos
        if vert:
            ra = QRectF(rect.left(), rect.top(), rect.width() * pos, rect.height())
            rb = QRectF(rect.left() + rect.width() * pos, rect.top(), rect.width() * (1 - pos), rect.height())
        else:
            ra = QRectF(rect.left(), rect.top(), rect.width(), rect.height() * pos)
            rb = QRectF(rect.left(), rect.top() + rect.height() * pos, rect.width(), rect.height() * (1 - pos))
        for i, r in ((a, ra), (b, rb)):
            if self.show_labels and cv.player(i):
                self._pill(p, r.left() + 8, r.top() + 8, self.slot_text(i), i == cv.active_slot, maxw=r.width())
            if i == cv.active_slot:
                self._frame(p, r, theme.ACCENT, 2)
            if self.drop_slot == i:
                c = QColor(theme.ACCENT)
                c.setAlpha(60)
                p.fillRect(r, c)

    @staticmethod
    def _frame(p, rect, color, w):
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(color), w))
        h = w / 2
        p.drawRect(rect.adjusted(h, h, -h, -h))
