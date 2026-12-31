"""펼침 표시(∨)가 보이는 목록 칸. 앱 QSS 는 화살표 그림을 지우므로(설치본에서도 되도록 그림 파일 없이) 아이콘 그림으로 그린다."""
from __future__ import annotations

from PySide6.QtCore import QPointF
from PySide6.QtGui import QIcon, QPainter
from PySide6.QtWidgets import QComboBox

from . import icons

ARROW_W = 14        # theme.QSS 의 QComboBox::drop-down 폭과 같아야 한다
_PAD_W = 2 + 6 * 2  # 테두리 1px 양쪽 + QSS padding 좌우 6px


class Combo(QComboBox):
    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        mode = QIcon.Normal if self.isEnabled() else QIcon.Disabled   # 꺼진 칸은 흐리게(아이콘 Disabled 색)
        pm = icons.icon("chevron_down", 18).pixmap(18, 18, mode, QIcon.Off)
        cx = self.width() - 1 - ARROW_W / 2
        p.drawPixmap(QPointF(cx - 9, self.height() / 2 - 9), pm)
        p.end()

    def fit_to_text(self):
        """가장 긴 항목이 잘리지 않을 최소 폭(글자 + 여백 + 펼침 표시 자리)"""
        fm = self.fontMetrics()
        longest = max((fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        self.setMinimumWidth(longest + _PAD_W + ARROW_W + 4)
