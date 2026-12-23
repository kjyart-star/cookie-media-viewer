"""타임라인(스크럽·A-B 구간·시퀀스 누락 프레임 표시)과 눌러서 전환하는 글자."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QBrush
from PySide6.QtWidgets import QLabel, QToolTip, QWidget

from . import theme


class ClickLabel(QLabel):
    clicked = Signal()
    clickedAt = Signal(float)   # 누른 곳의 x(라벨 안 좌표)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clickedAt.emit(e.position().x())
            self.clicked.emit()


class Timeline(QWidget):
    frameRequested = Signal(int)
    scrubStarted = Signal()
    scrubFinished = Signal(int)   # 놓은 위치(프레임)

    PAD = 7

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(24)
        self.setMinimumWidth(80)
        self.setMouseTracking(True)
        self.count = 0
        self.frame = 0
        self.ab: tuple[int | None, int | None] = (None, None)
        self.missing: list[int] = []
        self.cached: list[tuple[int, int]] = []   # 캐시가 만들어진 프레임 구간들(얇은 막대)
        self.chapters: list[int] = []   # 챕터 시작 프레임(눈금)
        self._down = False
        self.describe = None   # (프레임) -> 풍선에 보일 시간·프레임 글
        self.fps, self.first = 24.0, None

    def set_scale(self, fps, first):
        self.fps, self.first = fps, first

    def hover_text(self, x: float) -> str:
        """마우스 x 위치의 시간·프레임 글(없으면 빈 글)"""
        if not (self.isEnabled() and self.count > 1 and self.describe):
            return ""
        return self.describe(self._frame_at(x))

    def _show_hover(self, pos, gpos):
        h = self.hover_text(pos.x())
        if h:
            QToolTip.showText(gpos, f"<div><b>{h}</b></div>" + self.toolTip(), self)

    def event(self, ev):
        if ev.type() == QEvent.ToolTip:
            if self.hover_text(ev.pos().x()):
                self._show_hover(ev.pos(), ev.globalPos())
                return True
        return super().event(ev)

    def set_chapters(self, frames):
        frames = list(frames)
        if frames != self.chapters:
            self.chapters = frames
            self.update()

    def set_cached(self, runs):
        runs = list(runs)
        if runs != self.cached:
            self.cached = runs
            self.update()

    def set_state(self, count: int, frame: int, ab, missing):
        key = (count, frame, ab, tuple(missing))
        if key == getattr(self, "_key", None):
            return
        self._key = key
        self.count, self.frame, self.ab, self.missing = count, frame, ab, missing
        self.update()

    def _x(self, f: float) -> float:
        w = self.width() - 2 * self.PAD
        return self.PAD + (f / max(1, self.count - 1)) * w if self.count > 1 else self.PAD

    def _frame_at(self, x: float) -> int:
        w = max(1, self.width() - 2 * self.PAD)
        return max(0, min(self.count - 1, round((x - self.PAD) / w * (self.count - 1))))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cy = self.height() / 2
        track = QRectF(self.PAD, cy - 3, self.width() - 2 * self.PAD, 6)
        on = self.isEnabled() and self.count > 1
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.BG2 if on else theme.BG1))
        p.drawRoundedRect(track, 2, 2)
        if self.count > 1:
            # 눈금
            step = 1
            while self.count / step * 1.0 > (self.width() - 2 * self.PAD) / 6 and step < self.count:
                step *= 2
            p.setPen(QColor(theme.LINE))
            for f in range(0, self.count, step):
                x = self._x(f)
                p.drawLine(int(x), int(cy + 5), int(x), int(cy + 8))
            # 챕터 눈금(트랙 위쪽에 짧은 선)
            if self.chapters:
                p.setPen(QPen(QColor(theme.FG_DIM), 1.5))
                for f in self.chapters:
                    x = self._x(f)
                    p.drawLine(int(x), 2, int(x), int(cy - 5))
                p.setPen(Qt.NoPen)
            # 지나온 구간
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.FG_OFF if on else theme.LINE))
            p.drawRoundedRect(QRectF(track.left(), track.top(), self._x(self.frame) - track.left(), 6), 2, 2)
            # 캐시된 구간: 트랙 아래쪽에 가는 막대
            if self.cached:
                p.setBrush(QColor("#4fb477"))
                cell = max(1.0, (self.width() - 2 * self.PAD) / max(1, self.count - 1))
                for a0, b0 in self.cached:
                    x0, x1 = self._x(a0) - cell / 2, self._x(b0) + cell / 2
                    p.drawRect(QRectF(max(float(self.PAD), x0), cy + 1.0, min(x1, self.width() - self.PAD) - max(float(self.PAD), x0), 2))
            # A-B
            a, b = self.ab
            if a is not None or b is not None:
                xa = self._x(a) if a is not None else track.left()
                xb = self._x(b) if b is not None else track.right()
                c = QColor(theme.ACCENT)
                c.setAlpha(70)
                p.setBrush(c)
                p.drawRect(QRectF(min(xa, xb), 2, abs(xb - xa), self.height() - 4))
                p.setBrush(QColor(theme.ACCENT))
                if a is not None:
                    p.drawRect(QRectF(xa - 1, 2, 2, self.height() - 4))
                if b is not None:
                    p.drawRect(QRectF(xb - 1, 2, 2, self.height() - 4))
            # 누락 프레임
            if self.missing:
                p.setPen(Qt.NoPen)
                cell = max(2.0, (self.width() - 2 * self.PAD) / max(1, self.count - 1))
                for f in self._runs(self.missing):
                    x0, x1 = self._x(f[0]) - cell / 2, self._x(f[1]) + cell / 2
                    p.setBrush(QColor(theme.BG0))
                    p.drawRect(QRectF(x0, cy - 3, x1 - x0, 6))
                    p.setBrush(QBrush(QColor(theme.FG_DIM), Qt.BDiagPattern))
                    p.drawRect(QRectF(x0, cy - 3, x1 - x0, 6))
            # 재생 위치
            x = self._x(self.frame)
            p.setBrush(QColor(theme.ACCENT if on else theme.FG_OFF))
            p.drawRoundedRect(QRectF(x - 1.5, 3, 3, self.height() - 6), 1, 1)
        p.end()

    @staticmethod
    def _runs(nums):
        runs, start, prev = [], None, None
        for n in nums:
            if start is None:
                start = prev = n
            elif n == prev + 1:
                prev = n
            else:
                runs.append((start, prev))
                start = prev = n
        if start is not None:
            runs.append((start, prev))
        return runs

    def _scrub(self, e):
        if self.isEnabled() and self.count > 1:
            self.frameRequested.emit(self._frame_at(e.position().x()))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._down = True
            if self.isEnabled() and self.count > 1:
                self.scrubStarted.emit()
            self._scrub(e)

    def mouseMoveEvent(self, e):
        if self._down:
            self._scrub(e)
        elif QToolTip.isVisible():
            self._show_hover(e.position().toPoint(), e.globalPosition().toPoint())

    def mouseReleaseEvent(self, e):
        if self._down and self.isEnabled() and self.count > 1:
            self.scrubFinished.emit(self._frame_at(e.position().x()))
        self._down = False
