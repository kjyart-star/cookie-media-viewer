"""캔버스 위에 얹는 투명 표시층: 슬롯 라벨(파일명·해상도·오프셋), 선택 테두리, 빈 슬롯 안내, 드롭 대상 강조.
마우스는 통과시키고 캔버스 캡처(스크린샷)에는 들어가지 않는다."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..media import Sequence
from . import actions as AC
from .actions import KM
from . import theme
from .entries import seq_label
from .i18n import tr


class SlotOverlay(QWidget):
    def __init__(self, canvas, sync, parent=None):
        super().__init__(parent)
        self.canvas, self.sync = canvas, sync
        self.show_labels = True
        self.show_frames = True   # 비교 중 슬롯 라벨에 그 슬롯의 현재 프레임
        self.osd = False          # 화면 위 큰 시간·프레임 글씨
        self.osd_text = ""
        self.drop_slot: int | None = None
        self.pills: list[tuple[int, QRectF]] = []  # 마지막으로 그린 슬롯 라벨(풍선용)
        self._new: list[tuple[int, QRectF]] = []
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
        fr = self._frame_label(i, p)
        parts = [str(i + 1), name] + ([res] if res else []) + ([f"{off:+d}f"] if off else []) + ([fr] if fr else [])
        return "  ".join(parts)

    def pill_at(self, pos):
        return next((s for s, r in self.pills if s is not None and r.contains(pos)), None)

    def _frame_label(self, i: int, p) -> str:
        """비교 중(슬롯 2개 이상)이고 영상·시퀀스일 때 그 슬롯의 현재 프레임(오프셋 반영). 시퀀스는 실제 파일 번호."""
        if not self.show_frames or sum(1 for q in self.canvas.players() if q is not None and q.source is not None) < 2:
            return ""
        if not p.has_media or p.frame_count <= 1:
            return ""
        n = p.frame
        if isinstance(p.source, Sequence):
            return f"#{p.source.first + n}"
        return f"#{n + 1}"

    def _paint_osd(self, p: QPainter):
        t = self.osd_text
        if not t:
            return
        a, b = t.split("\n", 1)
        f1 = QFont(self.font())
        f1.setPixelSize(30)
        f1.setBold(True)
        f1.setStyleHint(QFont.Monospace)
        f1.setFamily("Menlo")
        f2 = QFont(f1)
        f2.setPixelSize(20)
        from PySide6.QtGui import QFontMetrics
        m1, m2 = QFontMetrics(f1), QFontMetrics(f2)
        w = max(m1.horizontalAdvance(a), m2.horizontalAdvance(b)) + 28
        h = m1.height() + m2.height() + 18
        r = QRectF(16, self.height() - h - 16, w, h)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawRoundedRect(r, 6, 6)
        p.setFont(f1)
        p.setPen(QColor(theme.ACCENT))
        p.drawText(QRectF(r.left() + 14, r.top() + 6, w, m1.height()), Qt.AlignLeft | Qt.AlignVCenter, a)
        p.setFont(f2)
        p.setPen(QColor(theme.FG))
        p.drawText(QRectF(r.left() + 14, r.top() + 10 + m1.height(), w, m2.height()), Qt.AlignLeft | Qt.AlignVCenter, b)

    def _pill(self, p: QPainter, x: float, y: float, text: str, selected: bool, right=False, maxw=None, slot=None):
        fm = p.fontMetrics()
        maxw = max(60, (maxw or 600) - 16)
        text = fm.elidedText(text, Qt.ElideMiddle, int(maxw - 14))
        w = fm.horizontalAdvance(text) + 14
        r = QRectF(x - w if right else x, y, w, fm.height() + 6)
        self._new.append((slot, r))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(QColor(theme.ACCENT if selected else theme.FG))
        p.drawText(r, Qt.AlignCenter, text)

    def paintEvent(self, _e):
        cv = self.canvas
        self._new = []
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
                msg = (tr("overlay.drop", key=KM.first_key("open")) if empty_all else tr("overlay.empty", n=a + 1))
                p.drawText(rect, Qt.AlignCenter, msg)
            if self.show_labels and has:
                self._pill(p, rect.left() + 8, rect.top() + 8, self.slot_text(a), a == cv.active_slot and multi,
                           maxw=rect.width(), slot=a)
            if multi and a == cv.active_slot:
                self._frame(p, rect, theme.ACCENT, 2)
            elif multi:
                self._frame(p, rect, theme.LINE, 1)
            if self.drop_slot == a:
                c = QColor(theme.ACCENT)
                c.setAlpha(60)
                p.fillRect(rect, c)
                self._frame(p, rect, theme.ACCENT, 3)
        self._paint_osd(p)
        p.end()
        self.pills = self._new

    def _paint_pair(self, p, a, b, rect, multi):
        cv = self.canvas
        vert = cv.wipe_vertical
        if cv.layout == "diff":
            if self.show_labels:
                t = tr("overlay.diff", a=a + 1, b=b + 1)
                self._pill(p, rect.left() + 8, rect.top() + 8, t, False, maxw=rect.width())
                y = rect.top() + 34
                for i in (a, b):
                    if cv.player(i):
                        self._pill(p, rect.left() + 8, y, self.slot_text(i), i == cv.active_slot, maxw=rect.width(), slot=i)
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
                self._pill(p, r.left() + 8, r.top() + 8, self.slot_text(i), i == cv.active_slot, maxw=r.width(), slot=i)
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
