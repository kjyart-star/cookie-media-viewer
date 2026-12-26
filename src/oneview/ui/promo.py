"""폴더 사이드바 맨 아래의 쿠키플레이 배너. 누르면 홈페이지를 기본 브라우저로 열기만 한다(추적·네트워크 요청 없음)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractButton

from .i18n import tr
from .theme import BG1, BG2, FG_DIM, LINE

URL = "https://cookieplay.app/"
LOGO = Path(__file__).parents[1] / "assets" / "cookieplay_logo.png"
HEIGHT = 66
LOGO_MAX_W = 170
PAD = 10
GAP = 6


class Promo(QAbstractButton):
    """왼쪽 버튼을 위젯 안에서 눌렀다 떼야 clicked 가 난다(QAbstractButton 기본 동작)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.NoFocus)          # 뷰어 단축키가 계속 먹어야 한다
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(HEIGHT)
        self._logo = QPixmap(str(LOGO))
        self._scaled = QPixmap()
        self.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(URL)))
        self.retranslate()

    def retranslate(self):
        self.setText(tr("promo.text"))
        self.setAccessibleName(tr("promo.text"))
        self.setToolTip(tr("promo.tip"))
        self.update()

    def sizeHint(self):
        return QSize(LOGO_MAX_W + 2 * PAD, HEIGHT)

    def minimumSizeHint(self):
        return QSize(1, HEIGHT)

    def _logo_for(self, width: int) -> QPixmap:
        """화면 배율에 맞춘 픽셀 크기로 줄인 로고(레티나에서 선명하게)"""
        dpr = self.devicePixelRatioF()
        px = max(1, round(width * dpr))
        if self._scaled.width() != px or self._scaled.devicePixelRatio() != dpr:
            self._scaled = self._logo.scaledToWidth(px, Qt.SmoothTransformation)
            self._scaled.setDevicePixelRatio(dpr)
        return self._scaled

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BG2 if self.underMouse() else BG1))
        p.fillRect(0, 0, self.width(), 1, QColor(LINE))
        avail = self.width() - 2 * PAD
        if avail <= 0:
            return
        logo = self._logo_for(min(LOGO_MAX_W, avail))
        size = logo.deviceIndependentSize()
        font = self.font()
        font.setPixelSize(11)
        p.setFont(font)
        fm = p.fontMetrics()
        y = 1 + round((self.height() - 1 - size.height() - GAP - fm.height()) / 2)
        p.drawPixmap(round((self.width() - size.width()) / 2), y, logo)
        p.setPen(QColor(FG_DIM))
        p.drawText(QRect(PAD, y + round(size.height()) + GAP, avail, fm.height()), Qt.AlignCenter,
                   fm.elidedText(self.text(), Qt.ElideRight, avail))
