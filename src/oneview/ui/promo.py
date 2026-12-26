"""폴더 사이드바 맨 아래의 쿠키플레이 배너. 누르면 홈페이지를 기본 브라우저로 열기만 한다(추적·식별 정보 전송 없음).
로고·문구·링크는 promo_remote 가 받아 둔 캐시가 있으면 그것을, 없으면 앱에 든 기본값을 쓴다."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QRect, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractButton

from . import i18n, promo_remote
from .i18n import tr
from .theme import BG1, BG2, FG_DIM, LINE

URL = "https://cookieplay.app/"
LOGO = Path(__file__).parents[1] / "assets" / "cookieplay_logo.png"
HEIGHT = 66
LOGO_MAX_W = 170
LOGO_MAX_H = 36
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
        self.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.url)))
        self.reload()

    def reload(self):
        """캐시(없거나 깨졌으면 기본값)를 다시 읽어 그린다"""
        img = promo_remote.load("logo.png")
        url, self._texts = promo_remote.load("banner.json") or (None, {})
        self.url = url or URL
        self._logo = QPixmap(str(LOGO)) if img is None else QPixmap.fromImage(img)
        self._scaled = QPixmap()
        self.retranslate()

    def retranslate(self):
        text = self._texts.get(i18n.language()) or self._texts.get("en") or tr("promo.text")
        self.setText(text)
        self.setShortcut(QKeySequence())         # 받은 문구의 & 가 단축키가 되지 않게
        self.setAccessibleName(text)
        self.setToolTip(tr("promo.tip") if self.url == URL else urlsplit(self.url).hostname)
        self.update()

    def sizeHint(self):
        return QSize(LOGO_MAX_W + 2 * PAD, HEIGHT)

    def minimumSizeHint(self):
        return QSize(1, HEIGHT)

    def _logo_for(self, width: int) -> QPixmap:
        """비율을 지켜 (width x LOGO_MAX_H) 안에 맞춘 로고를 화면 배율의 픽셀 크기로(레티나에서 선명하게)"""
        dpr = self.devicePixelRatioF()
        px = (self._logo.size().scaled(width, LOGO_MAX_H, Qt.KeepAspectRatio) * dpr).expandedTo(QSize(1, 1))
        if self._scaled.size() != px or self._scaled.devicePixelRatio() != dpr:
            self._scaled = self._logo.scaled(px, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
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
