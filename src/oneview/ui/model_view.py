"""3D 보기 화면. ModelView = 그리는 칸(ModelCanvas) + 위에 얹은 조작(보기 방식·단추 줄·축 표시·동작 재생) + 오른쪽 정보 칸.

- 읽기는 model3d.worker(별도 프로세스), 텍스처 풀기는 스레드 4개, GL 에 올리기만 화면 스레드. 형태가 먼저 뜨고 텍스처가 채워진다.
- 가만히 있으면 다시 그리지 않는다. 타이머는 자동 회전·동작 재생·부드러운 이동 중에만, 그것도 화면에 보일 때만 돈다.
- 조작: 왼쪽 끌기 회전 · 오른쪽/가운데/⇧왼쪽 끌기 이동 · 가운데 클릭 그 지점을 중심으로 · 오른쪽 클릭 메뉴 · 휠/핀치 커서 기준 확대."""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
from PySide6.QtCore import QElapsedTimer, QEvent, QPoint, QPointF, QRectF, QRunnable, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QCursor, QFont, QImage, QPainter, QPen, QPixmap, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QProgressBar, QSlider,
                               QToolButton, QVBoxLayout, QWidget)

from .. import decoders
from ..media import disp
from ..model3d import blend, textures
from ..model3d.camera import PRESETS, Orbit
from ..model3d.scene import Model, ModelError
from ..model3d.worker import Loader
from . import actions as AC
from . import icons, theme
from .combo import Combo as _Combo
from .controls import left_panes_tip
from .daemonpool import DaemonPool
from .i18n import tr
from .update_ui import log

CLICK_PX = 4                       # 이만큼 움직이면 클릭이 아니라 끌기
SPIN = 2 * math.pi / 12            # 자동 회전: 12초에 한 바퀴
EASE = 0.22                        # 부드러운 이동 시간(초)
TICK = 16
TEX_TIME = 0.005                   # 한 프레임에서 텍스처 올리기에 쓰는 시간(초). 남은 조각은 다음 프레임에
MODES = ("material", "clay", "wire")
VIEWS = tuple(PRESETS)             # 시점 목록의 순서(맨 위가 처음 시점 「기본」)
BLEND_CACHE = 1024 ** 3
NARROW = 560                       # 3D 영역이 이보다 좁으면 정보 칸을 접고 보기 방식 목록을 한 줄 단추로


# ================= 그리는 칸 =================
class ModelCanvas(QOpenGLWidget):
    viewChanged = Signal()              # 카메라가 움직임(축 표시·시점 목록 갱신)
    menuRequested = Signal(QPoint)      # 끌지 않은 오른쪽 클릭(전역 좌표)
    poseChanged = Signal(float)         # 동작의 지금 시각(초)
    playChanged = Signal(bool)
    glFailed = Signal(str)
    glReset = Signal()                  # GL 이 새로 만들어짐: 텍스처를 다시 보내야 한다
    doubleClicked = Signal()            # 왼쪽 더블클릭(본 앱: 썸네일로)

    def __init__(self, parent=None):
        super().__init__(parent)
        f = QSurfaceFormat.defaultFormat()
        f.setVersion(4, 1)
        f.setProfile(QSurfaceFormat.CoreProfile)
        f.setDepthBufferSize(24)
        f.setSamples(4)
        self.setFormat(f)
        self.cam = Orbit()
        self.model: Model | None = None
        self.mode, self.bg, self.light, self.grid = "material", "dark", 1.0, True
        self.frames = 0                 # 그린 횟수(점검용)
        self._r = None
        self._fresh = False             # 아직 GL 에 올리지 않은 모델이 있다
        self._texq: deque = deque()
        self._drag: list | None = None  # [종류, 단추, 누른 곳, 마지막 곳, 문턱을 넘었는가]
        self._ease: tuple | None = None
        self._spin = self._play = False
        self.loop = True
        self.clip, self.time = -1, 0.0
        self._pose = False              # 자세를 다시 계산해야 한다
        self._clock = QElapsedTimer()
        self._clock.start()
        self._last = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(TICK)
        self._timer.timeout.connect(self._tick)
        self._watched: list = []
        self.insets = (0, 0)            # 위·아래에 얹은 것이 가리는 높이(px): 그 사이에 맞춰 놓는다
        self._auto = True               # 사용자가 옮기거나 확대하지 않았다: 칸·가리는 곳이 바뀌면 다시 맞춘다
        self.setMinimumSize(160, 120)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setContextMenuPolicy(Qt.PreventContextMenu)

    # ---- 모델 ----
    def set_model(self, m: Model | None):
        """새 모델(또는 비우기). 시점은 처음으로, 자동 회전·보기 방식은 그대로."""
        self.model, self._fresh = m, True
        self._texq.clear()
        self._ease, self._play, self.clip, self.time, self._pose = None, False, -1, 0.0, False
        if m is not None:
            self.cam.set_bounds(*m.meta["bounds"])
        self.cam.set_preset("home")
        self._auto = True
        self.cam.dist, self.cam.pivot = self.framed(self.cam)
        self._changed()

    def add_texture(self, i: int, tex: tuple):
        w, h, strips = tex
        self._texq.append([i, w, h, 0, deque(strips)])      # 번호, 폭, 높이, 다음 줄, 남은 조각
        self.update()

    def set_clip(self, i: int):
        self.clip, self.time, self._pose = i, 0.0, True
        self.poseChanged.emit(0.0)
        self._sync_timer()
        self.update()

    def set_playing(self, on: bool):
        on = bool(on) and self.duration > 0
        if on and self.time >= self.duration:
            self.time = 0.0
        if on != self._play:
            self._play = on
            self.playChanged.emit(on)
        self._sync_timer()

    @property
    def playing(self) -> bool:
        return self._play

    @property
    def duration(self) -> float:
        a = self.model.meta["anims"] if self.model is not None else []
        return a[self.clip]["duration"] if 0 <= self.clip < len(a) else 0.0

    def seek(self, sec: float):
        self.time, self._pose = min(max(sec, 0.0), self.duration), True
        self.poseChanged.emit(self.time)
        self.update()

    # ---- 보기 설정 ----
    def set_mode(self, mode: str):
        self.mode = mode
        self.update()

    def set_grid(self, on: bool):
        self.grid = bool(on)
        self.update()

    def set_background(self, name: str):
        self.bg = name
        self.update()

    def set_light(self, v: float):
        self.light = min(3.0, max(0.1, v))
        self.update()

    def set_spin(self, on: bool):
        self._spin = bool(on)
        self._sync_timer()

    @property
    def spin(self) -> bool:
        return self._spin

    # ---- 카메라 ----
    def _aspect(self) -> float:
        return max(self.width(), 1) / max(self.height(), 1)

    def _changed(self):
        self.viewChanged.emit()
        self.update()

    def go(self, yaw=None, pitch=None, dist=None, pivot=None):
        """그 상태까지 부드럽게. 안 보이는 동안은 바로 옮긴다."""
        a = self.cam.state()
        b = (a[0] if yaw is None else yaw, a[1] if pitch is None else pitch, a[2] if dist is None else dist, a[3] if pivot is None else np.array(pivot))
        if self._on_screen():
            self._ease = (a, b, self._now())
            self._sync_timer()
        else:
            self.cam.set_state(b)
            self._changed()

    def framed(self, cam: Orbit) -> tuple:
        """그 방향에서 가려지지 않는 자리에 물체를 놓는 (거리, 회전 중심)"""
        return cam.framed(self.width(), self.height(), *self.insets)

    def set_insets(self, top: int, bottom: int):
        if (top, bottom) != self.insets:
            self.insets = (top, bottom)
            self.refit()

    def refit(self):
        if not self._auto or self.model is None:
            return
        if self._ease is not None:       # 옮기는 중이면 도착할 방향에서 바로
            self.cam.yaw, self.cam.pitch = self._ease[1][:2]
            self._ease = None
        self.cam.dist, self.cam.pivot = self.framed(self.cam)
        self._changed()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.refit()

    def set_view(self, name: str):
        c = Orbit()
        c.set_bounds(self.cam.lo, self.cam.hi)
        c.set_preset(name)
        self._auto = True
        self.go(c.yaw, c.pitch, *self.framed(c))

    def home(self):
        self.set_view("home")

    def fit(self):
        """보는 방향은 두고 물체 전체가 들어오게"""
        self._auto = True
        self.go(None, None, *self.framed(self.cam))

    def zoom_by(self, factor: float, pos: QPointF | None = None):
        p = pos if pos is not None else QPointF(self.width() / 2, self.height() / 2)
        self._ease, self._auto = None, False
        self.cam.zoom(factor, p.x(), p.y(), self.width(), self.height())
        self._changed()

    def focus_at(self, pos: QPointF):
        """누른 지점(표면, 빈 곳이면 회전 중심 깊이)을 화면 가운데이자 회전 중심으로"""
        p = self.pick(pos)
        self._auto = False
        self.go(pivot=p if p is not None else self.cam.plane_point(pos.x(), pos.y(), self.width(), self.height()))

    # ---- GL ----
    def _reach(self) -> tuple | None:
        from ..model3d.renderer import floor_grid

        return floor_grid(self.cam.lo, self.cam.hi) if self.grid and self.model is not None else None

    def initializeGL(self):
        try:
            from ..model3d.renderer import Renderer

            self._r = Renderer()
        except Exception as e:  # noqa: BLE001  (GL 4.1 이 안 되는 컴퓨터: 화면에 알린다)
            self._r = None
            self.glFailed.emit(str(e))
            return
        self.context().aboutToBeDestroyed.connect(self._drop_gl, Qt.DirectConnection)
        if self.model is not None and not self._fresh:
            self._fresh = self._pose = True
            self._texq.clear()
            self.glReset.emit()

    def _drop_gl(self):
        if self._r is not None:
            self.makeCurrent()
            self._r.free()
            self._r = None
            self.doneCurrent()

    def shutdown(self):
        self._timer.stop()
        self._drop_gl()

    def release(self):
        """모델이 올려 둔 그래픽 메모리를 바로 놓는다(가려진 동안에는 paintGL 이 오지 않는다)"""
        if self._r is not None:
            self.makeCurrent()
            self._r.clear()
            self.doneCurrent()

    def paintGL(self):
        r = self._r
        if r is None:
            return
        self.frames += 1
        if self._fresh:
            self._fresh = False
            if self.model is None:
                r.clear()
            else:
                r.upload(self.model)
        t = self._now()
        while self._texq and self._now() - t < TEX_TIME:
            q = self._texq[0]
            q[3] = r.put_strip(*q[:4], q[4].popleft())
            if not q[4]:
                self._texq.popleft()
        if self._texq:
            QTimer.singleShot(0, self.update)
        if self._pose:
            self._pose = False
            r.set_pose(self.clip, self.time)
        d, g = self.devicePixelRatioF(), self._reach()
        r.draw(self.cam.view(), self.cam.proj(self._aspect(), g[3] if g else 0.0), max(1, round(self.width() * d)), max(1, round(self.height() * d)),
               mode=self.mode, grid=g, bg=self.bg, light=self.light, dpr=d)

    def pick(self, pos: QPointF) -> np.ndarray | None:
        if self._r is None or self._fresh:
            return None
        g = self._reach()
        self.makeCurrent()
        try:
            return self._r.pick(self.cam.view(), self.cam.proj(self._aspect(), g[3] if g else 0.0), pos.x(), pos.y(), self.width(), self.height())
        finally:
            self.doneCurrent()

    def grab_image(self, w: int = 0, h: int = 0) -> QImage:
        """지금 화면을 그림으로(위에 얹은 단추·정보는 빼고). 크기를 안 주면 화면 픽셀 그대로. 본 앱의 스크린샷에서 부른다."""
        d, g = self.devicePixelRatioF(), self._reach()
        w, h = w or max(1, round(self.width() * d)), h or max(1, round(self.height() * d))
        if self._r is None:
            return QImage()
        self.makeCurrent()
        try:
            a = self._r.image(self.cam.view(), self.cam.proj(w / h, g[3] if g else 0.0), w, h, mode=self.mode, grid=g, bg=self.bg, light=self.light, dpr=d)
        finally:
            self.doneCurrent()
        return QImage(a.data, w, h, w * 4, QImage.Format_RGBX8888).copy()

    # ---- 시간 ----
    def _now(self) -> float:
        return self._clock.nsecsElapsed() / 1e9

    def _on_screen(self) -> bool:
        w = self.window()
        if not self.isVisible() or w.isMinimized():
            return False
        h = w.windowHandle()
        return h is None or h.isExposed() or w.testAttribute(Qt.WA_DontShowOnScreen)      # 다른 창에 완전히 가려져도 멈춘다

    def _sync_timer(self):
        """할 일이 있고 화면에 보일 때만 타이머를 돌린다"""
        want = (self._ease is not None or self._play or (self._spin and self._drag is None)) and self._on_screen()
        if want and not self._timer.isActive():
            self._last = self._now()
            self._timer.start()
        elif not want:
            self._timer.stop()

    def _tick(self):
        now = self._now()
        dt, self._last = min(now - self._last, 0.1), now
        moved = False
        if self._ease is not None:
            a, b, t0 = self._ease
            u = min(1.0, (now - t0) / EASE)
            s = 1 - (1 - u) ** 3
            turn = (b[0] - a[0] + math.pi) % (2 * math.pi) - math.pi
            self.cam.set_state((a[0] + turn * s, a[1] + (b[1] - a[1]) * s, a[2] * (b[2] / a[2]) ** s, a[3] + (b[3] - a[3]) * s))
            moved = True
            if u >= 1:
                self._ease = None
        elif self._spin and self._drag is None:
            self.cam.yaw = (self.cam.yaw + SPIN * dt) % (2 * math.pi)
            moved = True
        if self._play and self.duration > 0:
            t = self.time + dt
            if t >= self.duration:
                t = t % self.duration if self.loop else self.duration
                if not self.loop:
                    self._play = False
                    self.playChanged.emit(False)
            self.time, self._pose = t, True
            self.poseChanged.emit(t)
        if moved:
            self.viewChanged.emit()
        self.update()
        self._sync_timer()

    def showEvent(self, e):
        super().showEvent(e)
        w = self.window()
        for o in (w, w.windowHandle()):
            if o is not None and o not in self._watched:
                o.installEventFilter(self)
                self._watched.append(o)
        self._sync_timer()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._drag = None
        self._timer.stop()

    def eventFilter(self, _o, e):
        if e.type() in (QEvent.WindowStateChange, QEvent.Expose):
            QTimer.singleShot(0, self._sync_timer)
        return False

    # ---- 마우스 ----
    def event(self, e):
        if e.type() == QEvent.NativeGesture and e.gestureType() == Qt.ZoomNativeGesture:
            self.zoom_by(max(0.2, 1 + e.value()), e.position())
            return True
        return super().event(e)

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy:
            self.zoom_by(1.15 ** (dy / 120.0), e.position())
        e.accept()

    def mousePressEvent(self, e):
        if self._drag is not None:
            return                       # 다른 단추로 끄는 중: 먼저 누른 것만 따른다
        left = "pan" if e.modifiers() & Qt.ShiftModifier else "rotate"
        kind = {Qt.LeftButton: left, Qt.MiddleButton: "middle", Qt.RightButton: "right"}.get(e.button())
        if kind is None:
            return super().mousePressEvent(e)
        self._ease = None
        self._drag = [kind, e.button(), e.position(), e.position(), e.button() == Qt.LeftButton]
        self._sync_timer()               # 잡고 있는 동안 자동 회전을 멈춘다

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.doubleClicked.emit()
        else:
            self.mousePressEvent(e)

    def mouseMoveEvent(self, e):
        d, p = self._drag, e.position()
        if d is None:
            return
        if not e.buttons() & d[1]:       # 창 밖에서 단추를 놓았다
            return self._end_drag()
        if not d[4]:
            if (p - d[2]).manhattanLength() < CLICK_PX:
                return
            d[4] = True
        dx, dy = p.x() - d[3].x(), p.y() - d[3].y()
        d[3], self._auto = p, False
        if d[0] == "rotate":
            self.cam.rotate(dx, dy)
        else:
            self.cam.pan(dx, dy, self.height())
        self._changed()

    def mouseReleaseEvent(self, e):
        d = self._drag
        if d is None or e.button() != d[1]:
            return
        self._end_drag()
        if not d[4] and d[0] == "middle":
            self.focus_at(d[2])
        elif not d[4] and d[0] == "right":
            self.menuRequested.emit(e.globalPosition().toPoint())

    def _end_drag(self):
        self._drag = None
        self._sync_timer()


# ================= 위에 얹는 것 =================
class AxisGizmo(QWidget):
    """축 표시. X·Y·Z 와 반대쪽 점을 누르면 그 방향에서 본다."""

    picked = Signal(str)
    ENDS = (("right", (1, 0, 0), "#e5545c", "X"), ("left", (-1, 0, 0), "#e5545c", ""), ("top", (0, 1, 0), "#74b13d", "Y"),
            ("bottom", (0, -1, 0), "#74b13d", ""), ("front", (0, 0, 1), "#4b86e6", "Z"), ("back", (0, 0, -1), "#4b86e6", ""))

    def __init__(self, cam: Orbit, parent=None):
        super().__init__(parent)
        self.cam = cam
        self.hot = ""
        self.setFixedSize(92, 92)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def ends(self) -> list[tuple[float, str, QPointF, str, str]]:
        """(앞뒤 깊이, 시점 이름, 자리, 색, 글자) 뒤에 있는 것부터"""
        b, c, r = self.cam.basis(), self.width() / 2, self.width() / 2 - 12
        out = []
        for name, v, color, label in self.ENDS:
            x, y, z = b @ np.array(v, float)
            out.append((float(z), name, QPointF(c + x * r, c - y * r), color, label))
        return sorted(out, key=lambda q: q[0])

    def _hit(self, pos: QPointF) -> str:
        return next((n for _z, n, p, _c, _l in reversed(self.ends()) if (p - pos).manhattanLength() < 13), "")

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        c = QPointF(self.width() / 2, self.height() / 2)
        for z, name, q, color, label in self.ends():
            col = QColor(color).darker(100 + int(45 * (1 - z)))
            r = 8.5 if label else 5.5
            if label:
                p.setPen(QPen(col, 2))
                p.drawLine(c, q)
            p.setPen(QPen(QColor("#ffffff") if name == self.hot else col, 1.4))
            p.setBrush(col if label else QColor(col.red(), col.green(), col.blue(), 90))
            p.drawEllipse(q, r, r)
            if label:
                p.setPen(QColor("#101012"))
                p.drawText(QRectF(q.x() - 9, q.y() - 9, 18, 18), Qt.AlignCenter, label)

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self.hot:
            self.hot = h
            self.setToolTip(tr(f"m3d.view.{h}") if h else "")
            self.update()

    def leaveEvent(self, _e):
        self.hot = ""
        self.update()

    def mousePressEvent(self, e):
        h = self._hit(e.position())
        if e.button() == Qt.LeftButton and h:
            self.picked.emit(h)


class _ModeRow(QAbstractButton):
    """보기 방식 한 줄: 이름 + 짧은 설명"""

    def __init__(self, mode: str, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.setCheckable(True)
        self.setFixedSize(196, 26)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        if on or self.underMouse():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT if on else theme.BG3))
            p.drawRoundedRect(self.rect(), 4, 4)
        r = self.rect().adjusted(9, 0, -9, 0)
        p.setPen(QColor("#1a1a1a" if on else theme.FG))
        p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, tr(f"m3d.mode.{self.mode}"))
        p.setPen(QColor("#4d3a1a" if on else theme.FG_DIM))
        p.drawText(r, Qt.AlignVCenter | Qt.AlignRight, tr(f"m3d.mode.{self.mode}.d"))

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


QSS = f"""
#m3dcard {{ background: rgba(23,23,26,225); border: 1px solid {theme.LINE}; border-radius: 6px; }}
#m3dcard QToolButton {{ border-radius: 4px; }}
#m3dhint {{ color: rgba(207,207,212,190); background: rgba(15,15,17,130); border-radius: 9px; padding: 3px 11px; font-size: 11px; }}
#m3dnote {{ color: {theme.FG}; background: rgba(23,23,26,225); border: 1px solid {theme.LINE}; border-radius: 6px; padding: 6px 12px; }}
#m3dstatus {{ color: {theme.FG}; background: rgba(23,23,26,225); border-radius: 6px; padding: 9px 16px; font-size: 13px; }}
#m3dpreview {{ background: transparent; }}
#m3dcard QProgressBar {{ border: none; border-radius: 2px; background: {theme.BG3}; max-height: 4px; }}
#m3dcard QProgressBar::chunk {{ background: {theme.ACCENT}; border-radius: 2px; }}
#m3dhead {{ color: {theme.FG_DIM}; font-size: 11px; }}
#m3dinfo {{ background: {theme.BG1}; border-left: 1px solid {theme.LINE}; }}
#m3dinfo QLabel#key {{ color: {theme.FG_DIM}; }}
#m3dinfo QLabel#sec {{ color: {theme.FG}; font-weight: 600; }}
"""


def _card() -> QFrame:
    f = QFrame()
    f.setObjectName("m3dcard")
    return f


def _tool(name: str, checkable: bool = False) -> QToolButton:
    b = QToolButton()
    b.setIcon(icons.icon(name))
    b.setFixedSize(28, 28)
    b.setCheckable(checkable)
    return b


# ================= 정보 칸 =================
def _human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return ""


def _length(v: float, unit: str) -> str:
    s = f"{v:,.1f}" if v >= 100 else f"{v:.3g}"
    return f"{s} {tr('m3d.info.unit.voxel') if unit == 'voxel' else unit}".rstrip()


def info_rows(path: Path, m: Model) -> list[tuple[str, list[tuple[str, str]]]]:
    """[(묶음 이름, [(항목, 값)])] — 정보 칸에 보일 글. 화면 없이 시험할 수 있게 따로 둔다."""
    a, k = m.meta, "m3d.info."
    unit = a["unit"]
    try:
        size = _human(path.stat().st_size)
    except OSError:
        size = "—"
    general = [(tr(k + "name"), disp(path.name)), (tr(k + "format"), a["format"]), (tr(k + "size"), size)]
    if a.get("app"):
        general.append((tr(k + "app"), a["app"]))
    if a.get("preview_only"):
        return [(tr(k + "general"), general)]
    general += [(tr(k + "unit"), tr(k + "unit.voxel") if unit == "voxel" else unit or tr(k + "unit.none")), (tr(k + "objects"), f"{a['objects']:,}")]
    lo, hi = a["bounds"]
    shape = [(tr(k + "tris"), f"{a['tris']:,}"), (tr(k + "verts"), f"{a['verts']:,}")]
    shape += [(tr(k + n), _length(hi[i] - lo[i], unit)) for n, i in (("w", 0), ("d", 2), ("h", 1))]
    mats = len(a["materials"]) - ("default_material" in a)
    ext = len(a["images"]) - a["tex_embedded"]
    mat = [(tr(k + "mats"), f"{mats:,}"), (tr(k + "tex"), f"{a['tex_embedded']:,}")] + ([(tr(k + "tex_ext"), f"{ext:,}")] if ext else [])
    out = [(tr(k + "general"), general), (tr(k + "shape"), shape), (tr(k + "mat"), mat)]
    if a["anims"]:
        secs = [x["duration"] for x in a["anims"]]
        span = f"{min(secs):.1f}" if max(secs) - min(secs) < 0.05 else f"{min(secs):.1f}–{max(secs):.1f}"
        out.append((tr(k + "anim"), [(tr(k + "anims"), str(len(secs))), (tr(k + "len"), tr(k + "sec", n=span))]))
    return out


class _InfoPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("m3dinfo")
        self.setFixedWidth(248)
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(14, 12, 14, 12)
        self._box.setSpacing(0)
        self._rows = QWidget()
        self._box.addWidget(self._rows)
        self._box.addStretch(1)

    def set_rows(self, groups: list):
        old, self._rows = self._rows, QWidget()
        g = QGridLayout(self._rows)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(5)
        g.setColumnStretch(1, 1)
        r = 0
        for title, rows in groups:
            h = QLabel(title)
            h.setObjectName("sec")
            h.setContentsMargins(0, 12 if r else 0, 0, 2)
            g.addWidget(h, r, 0, 1, 2)
            for key, val in rows:
                r += 1
                a, b = QLabel(key), QLabel()
                a.setObjectName("key")
                b.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                b.setText(b.fontMetrics().elidedText(val, Qt.ElideMiddle, 134))
                b.setToolTip(val if b.text() != val else "")
                g.addWidget(a, r, 0)
                g.addWidget(b, r, 1)
            r += 1
        self._box.replaceWidget(old, self._rows)
        old.hide()               # 지워지기 전까지 새 글과 겹쳐 보이지 않게
        old.deleteLater()

    def add_bottom(self, w: QWidget):
        self._box.addWidget(w)


class _TexJob(QRunnable):
    def __init__(self, done, gen: int, i: int, img: dict, arr: dict, limit: int):
        super().__init__()
        self.done, self.args = done, (gen, i, img, arr, limit)

    def run(self):
        gen, i, img, arr, limit = self.args
        tex = textures.decode(img, arr, limit)
        try:
            self.done(gen, i, tex)
        except RuntimeError:            # 창이 먼저 닫혔다
            pass


# ================= 화면 전체 =================
def cache_dir() -> Path:
    d = os.environ.get("ONEVIEW_CACHE_DIR")
    return (Path(d) if d else decoders.cache_dir()) / "model3d"


class ModelView(QWidget):
    shown = Signal()                     # 형태가 화면에 올라옴
    failed = Signal(str)                 # 열지 못함(ModelError 의 code)
    _msg = Signal(int, str, object, object)
    _tex = Signal(int, int, object)
    _blend = Signal(int, object)
    fullscreenRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path: Path | None = None
        self.model: Model | None = None
        self.menu_extra = None           # callable(QMenu): 본 앱이 오른쪽 클릭 메뉴에 항목을 더할 때
        self._id = 0                     # 지금 기다리는 읽기 요청
        self._gen = 0                    # 파일을 열 때마다 +1(늦게 온 텍스처·변환 결과를 버린다)
        self._proc = None                # 돌고 있는 Blender
        self._thread = None              # Blender 를 기다리는 스레드
        self.info_on = True              # 정보 칸을 보일 것인가(본 앱이 설정에 기억)
        self._info_forced = False        # 사용자가 직접 켰다: 좁아도 접지 않는다
        self._immersive = False          # 전체 화면: 단추·정보는 마우스를 움직일 때만, 정보 칸은 3D 위에 겹친다
        self._chrome = True              # 지금 단추·정보를 보이는가
        self._loader = Loader(self._msg.emit)
        self._pool = DaemonPool(4)
        self._msg.connect(self._on_message)
        self._tex.connect(self._on_texture)
        self._blend.connect(self._on_blend)
        self.setStyleSheet(QSS)
        lay = self._lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.gl = ModelCanvas()
        self.info = _InfoPanel()
        lay.addWidget(self.gl, 1)
        lay.addWidget(self.info)
        self._build()
        self.gl.installEventFilter(self)
        self.gl.viewChanged.connect(self._view_changed)
        self.gl.menuRequested.connect(self._popup_menu)
        self.gl.poseChanged.connect(self._pose_changed)
        self.gl.playChanged.connect(self._play_changed)
        self.gl.glFailed.connect(lambda _e: self._fail("gl"))
        self.gl.glReset.connect(self._decode_textures)
        for w in [self.gl, self.info, *self.gl.findChildren(QWidget), *self.info.findChildren(QWidget)]:
            w.setMouseTracking(True)     # 전체 화면에서 어느 위에서 움직여도 본 앱이 알게
            if isinstance(w, QAbstractButton | QSlider | QComboBox):
                w.setFocusPolicy(Qt.NoFocus)   # 키는 늘 본 앱 단축키로(Space·Enter 가 단추를 누르지 않게)
        self._slow = QTimer(self)        # 금방 열리는 파일에서 「불러오는 중」이 번쩍이지 않게
        self._slow.setSingleShot(True)
        self._slow.setInterval(200)
        self._slow.timeout.connect(lambda: self._status("m3d.loading"))
        self._since = 0.0                # Blender 변환을 시작한 때
        self._busy = QTimer(self)        # 변환 중에만: 문구의 지난 초
        self._busy.setInterval(1000)
        self._busy.timeout.connect(lambda: self._status("m3d.blend.busy"))
        self.retranslate()
        self._view_changed()
        self._reset()

    # ---- 만들기 ----
    def _build(self):
        g = self.gl
        self.modes = _card()
        v = QVBoxLayout(self.modes)
        v.setContentsMargins(7, 7, 7, 7)
        v.setSpacing(2)
        self.mode_head = QLabel()
        self.mode_head.setObjectName("m3dhead")
        self.mode_head.setContentsMargins(3, 0, 0, 3)
        v.addWidget(self.mode_head)
        self.mode_btns = {}
        grp = QButtonGroup(self)
        for m in MODES:
            b = self.mode_btns[m] = _ModeRow(m)
            b.clicked.connect(lambda _c=False, m=m: self.set_mode(m))
            grp.addButton(b)
            v.addWidget(b)
        self.mode_btns["material"].setChecked(True)
        self.b_mode = QToolButton()      # 좁을 때: 고른 방식 이름의 한 줄 단추
        self.b_mode.setObjectName("textbtn")
        self.b_mode.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.b_mode)
        menu.setToolTipsVisible(True)
        acts = QActionGroup(menu)
        self.mode_acts = {}
        for m in MODES:
            a = self.mode_acts[m] = menu.addAction("", lambda m=m: self.set_mode(m))
            a.setCheckable(True)
            acts.addAction(a)
        self.mode_acts["material"].setChecked(True)
        self.b_mode.setMenu(menu)
        self.b_mode.hide()
        v.addWidget(self.b_mode)

        self.bar = _card()
        h = QHBoxLayout(self.bar)
        h.setContentsMargins(4, 4, 4, 4)
        h.setSpacing(2)
        self.tools = {}
        left = self.tools["left"] = _tool("panel", True)    # 왼쪽 창 접기/펴기(연결은 main_window)
        left.setContextMenuPolicy(Qt.CustomContextMenu)
        h.addWidget(left)
        for key, ic, fn, chk in (("zoom_in", "m3d_plus", lambda: g.zoom_by(1.25), False), ("zoom_out", "m3d_minus", lambda: g.zoom_by(0.8), False),
                                 ("home", "home", g.home, False), ("fit", "m3d_fit", g.fit, False), ("grid", "m3d_grid", self.set_grid, True),
                                 ("spin", "m3d_spin", self.set_spin, True), ("info", "m3d_info", self.set_info, True),
                                 ("full", "fullscreen", self.fullscreenRequested.emit, False), ("help", "m3d_help", self._toggle_help, True)):
            b = self.tools[key] = _tool(ic, chk)
            b.clicked.connect((lambda on, fn=fn: fn(on)) if chk else (lambda _c=False, fn=fn: fn()))
            h.addWidget(b)
        self.tools["grid"].setChecked(True)

        self.nav = QWidget()
        n = QVBoxLayout(self.nav)
        n.setContentsMargins(0, 0, 0, 0)
        n.setSpacing(6)
        self.gizmo = AxisGizmo(g.cam)
        self.gizmo.picked.connect(self.set_view)
        self.view_box = _Combo()
        self.view_box.setFixedWidth(104)
        self.view_box.activated.connect(lambda i: self.set_view(VIEWS[i]))
        n.addWidget(self.gizmo, 0, Qt.AlignHCenter)
        n.addWidget(self.view_box, 0, Qt.AlignHCenter)

        self.anim = _card()
        a = QHBoxLayout(self.anim)
        a.setContentsMargins(6, 4, 10, 4)
        a.setSpacing(6)
        self.b_play, self.b_loop = _tool("play"), _tool("loop_all", True)
        self.b_loop.setIcon(icons.icon("loop_none"))
        self.b_loop.setChecked(True)
        self.b_play.clicked.connect(lambda: g.set_playing(not g.playing))
        self.b_loop.toggled.connect(lambda on: setattr(g, "loop", on))
        self.clip_box = _Combo()
        self.clip_box.activated.connect(self.set_clip)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.sliderMoved.connect(lambda x: g.seek(g.duration * x / 1000))
        self.seek.sliderPressed.connect(lambda: g.set_playing(False))
        self.time = QLabel()
        self.time.setFixedWidth(86)
        self.time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for w in (self.b_play, self.clip_box, self.b_loop, self.seek, self.time):
            a.addWidget(w)

        self.hint, self.note, self.status, self.help_card, self.preview = QLabel(), QLabel(), QLabel(), _card(), QLabel()
        for w, name in ((self.hint, "m3dhint"), (self.note, "m3dnote"), (self.status, "m3dstatus"), (self.preview, "m3dpreview")):
            w.setObjectName(name)
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
            w.setAlignment(Qt.AlignCenter)
        self.help_grid = QGridLayout(self.help_card)
        self.help_grid.setContentsMargins(14, 10, 14, 12)
        self.help_grid.setHorizontalSpacing(18)
        self.convert = _card()           # Blender 변환 중: 진행 표시와 취소
        c = QHBoxLayout(self.convert)
        c.setContentsMargins(12, 6, 6, 6)
        c.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(160, 4)
        self.b_cancel = QToolButton()
        self.b_cancel.setObjectName("textbtn")
        self.b_cancel.clicked.connect(self.cancel_convert)
        c.addWidget(self.progress)
        c.addWidget(self.b_cancel)
        self._over = (self.preview, self.modes, self.bar, self.nav, self.hint, self.anim, self.note, self.status, self.convert, self.help_card)
        for w in self._over:
            w.setParent(g)
            if not w.testAttribute(Qt.WA_TransparentForMouseEvents):
                w.setAttribute(Qt.WA_NoMousePropagation)      # 빈 곳 클릭·더블클릭이 3D 회전·돌아가기가 되지 않게
        for w in (self.anim, self.note, self.status, self.convert, self.help_card, self.preview):
            w.hide()

        low = QWidget()
        s = QGridLayout(low)
        s.setContentsMargins(0, 10, 0, 0)
        s.setVerticalSpacing(8)
        self.screen_head, self.light_lab, self.bg_lab = QLabel(), QLabel(), QLabel()
        self.screen_head.setObjectName("sec")
        self.light_lab.setObjectName("key")
        self.bg_lab.setObjectName("key")
        self.light = QSlider(Qt.Horizontal)
        self.light.setRange(20, 250)
        self.light.setValue(100)
        self.light.valueChanged.connect(lambda x: g.set_light(x / 100))
        s.addWidget(self.screen_head, 0, 0, 1, 2)
        s.addWidget(self.light_lab, 1, 0)
        s.addWidget(self.light, 1, 1)
        s.addWidget(self.bg_lab, 2, 0)
        row = QHBoxLayout()
        row.setSpacing(0)
        self.bg_btns = {}
        grp = QButtonGroup(self)
        for i, k in enumerate(("dark", "mid", "light")):
            b = self.bg_btns[k] = QToolButton()
            b.setObjectName("kindbtn")
            b.setProperty("seg", ("first", "mid", "last")[i])
            b.setCheckable(True)
            b.setFixedHeight(24)
            b.clicked.connect(lambda _c=False, k=k: self.set_background(k))
            grp.addButton(b)
            row.addWidget(b)
        self.bg_btns["dark"].setChecked(True)
        s.addLayout(row, 2, 1, Qt.AlignRight)
        self.info.add_bottom(low)

    def retranslate(self):
        """언어를 바꾼 뒤 글을 다시 넣는다"""
        self.mode_head.setText(tr("m3d.mode"))
        for m, b in self.mode_btns.items():
            b.update()
            self.mode_acts[m].setText(tr(f"m3d.mode.{m}"))
            self.mode_acts[m].setToolTip(tr(f"m3d.mode.{m}.d"))
        self.b_mode.setText(tr(f"m3d.mode.{self.gl.mode}"))
        self.b_mode.setToolTip(AC.plain_tip(tr("m3d.mode"), tr(f"m3d.mode.{self.gl.mode}.d"), AC.KM.first_key("m3d_shade")))
        for k, aid in (("zoom_in", "zoom_in"), ("zoom_out", "zoom_out"), ("home", "m3d_home"), ("fit", "m3d_fit"), ("grid", "m3d_grid"),
                       ("spin", "m3d_spin"), ("info", "m3d_info"), ("full", "fullscreen")):
            self.tools[k].setToolTip(AC.tip(aid))
        self.tools["left"].setToolTip(left_panes_tip())
        self.tools["help"].setToolTip(AC.plain_tip(tr("m3d.help"), tr("m3d.help.d")))
        for m, b in self.mode_btns.items():
            b.setToolTip(AC.plain_tip(tr(f"m3d.mode.{m}"), tr(f"m3d.mode.{m}.d"), AC.KM.first_key("m3d_shade")))
        for w, k in ((self.b_loop, "loop"), (self.clip_box, "clips"), (self.seek, "seek"), (self.light, "light"), (self.b_cancel, "cancel"),
                     *((b, "bg") for b in self.bg_btns.values())):
            w.setToolTip(AC.plain_tip(tr(f"m3d.{k}"), tr(f"m3d.{k}.d")))
        self.b_cancel.setText(tr("m3d.cancel"))
        self.hint.setText(tr("m3d.hint"))
        self.view_box.blockSignals(True)
        self.view_box.clear()
        self.view_box.addItems([tr(f"m3d.view.{v}") for v in VIEWS])
        self.view_box.setPlaceholderText(tr("m3d.view.free"))
        self.view_box.blockSignals(False)
        self.view_box.setToolTip(AC.plain_tip(tr("m3d.view"), tr("m3d.view.d")))
        while self.help_grid.count():
            old = self.help_grid.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for r, line in enumerate(tr("m3d.help.text").split("\n")):
            for c, s in enumerate(line.split("\t")):
                w = QLabel(s)
                w.setObjectName("" if c else "m3dhead")
                self.help_grid.addWidget(w, r, c)
        self.screen_head.setText(tr("m3d.info.screen"))
        self.light_lab.setText(tr("m3d.light"))
        self.bg_lab.setText(tr("m3d.bg"))
        for k, b in self.bg_btns.items():
            b.setText(tr(f"m3d.bg.{k}"))
        self._play_changed(self.gl.playing)
        if not self.status.isHidden():
            self._status(*self._status_keys)
        if self.model is not None:
            for i, a in enumerate(self.model.meta["anims"][:self.clip_box.count()]):
                if not a["name"]:
                    self.clip_box.setItemText(i, tr("m3d.clip", n=i + 1))
        self._refresh()
        self._view_changed()

    # ---- 열기 ----
    def open(self, path):
        """파일 열기. 화면 스레드를 막지 않는다: 형태가 준비되면 shown, 못 열면 failed."""
        self._stop_blend()
        self.path = Path(path)
        self._gen += 1
        self._reset()
        self._id = self._loader.request(self.path)
        self._slow.start()

    def warm(self):
        """곧 3D 파일을 열 것 같을 때(3D 파일이 있는 폴더에 들어왔을 때) 읽기 프로세스를 미리 띄운다"""
        self._loader.warm()

    def close_model(self):
        """비우기(다른 종류의 파일로 넘어갈 때). GL 메모리도 놓는다."""
        self._stop_blend()
        self._loader.cancel()
        self._id, self._gen, self.path = 0, self._gen + 1, None
        self._reset()
        self.gl.release()

    def shutdown(self):
        self._gen += 1                   # 막 시작하는 Blender 도 started() 에서 바로 끈다
        self._stop_blend()
        if self._thread is not None:
            self._thread.join(3.0)
        self._loader.close()
        self._pool.clear()
        self._pool.waitForDone(3000)
        self.gl.shutdown()

    def _reset(self):
        self.model = None
        self.gl.set_model(None)
        self._slow.stop()
        for w in (self.anim, self.note, self.status, self.convert, self.preview):
            w.hide()
        self.status.clear()      # 가려진 옛 안내가 언어를 바꾼 뒤에 남지 않게
        self._refresh()

    def _on_message(self, rid: int, kind: str, meta: dict, arr: dict):
        if rid != self._id:
            return
        if kind == "error":
            self._fail(meta["code"])
        elif kind == "model":
            m = Model(meta, arr)
            if meta.get("preview_only"):
                self._show_preview(m)
            else:
                self._show(m)
        elif kind == "anim" and self.model is not None and meta["anims"]:
            self.model.meta["anims"] = meta["anims"]
            self.model.arr |= arr
            self._show_anims()

    def _show(self, m: Model):
        self._slow.stop()
        self.status.hide()
        self.status.clear()
        self.preview.hide()
        self.model = m
        self.gl.set_model(m)
        self._decode_textures()
        self._refresh()
        self.shown.emit()

    def _fail(self, code: str):
        self._slow.stop()
        self._status(f"m3d.err.{code}")
        self.failed.emit(code)

    def _status(self, *keys: str):
        self._status_keys = keys         # 언어를 바꾸면 다시 옮긴다
        self.status.setText("\n".join(tr(k, n=int(time.monotonic() - self._since)) for k in keys))
        self.status.show()
        self._place()

    def _refresh(self):
        """정보 칸과 알림 글"""
        m = self.model
        self.info.set_rows(info_rows(self.path, m) if m is not None and self.path is not None else [])
        self.note.setText("\n".join(tr(f"m3d.note.{c}", n=n) for c, n in m.meta["notes"]) if m is not None else "")
        self._apply_chrome()

    # ---- 텍스처 ----
    def _decode_textures(self):
        m = self.model
        if m is None:
            return
        used = {r[0] for x in m.meta["materials"] for r in x["tex"].values()}
        limit = textures.side_limit(len(used))
        for i in sorted(used):
            if "src" in m.meta["images"][i] or "blob" in m.meta["images"][i]:
                self._pool.start(_TexJob(self._tex.emit, self._gen, i, m.meta["images"][i], m.arr, limit))

    def _on_texture(self, gen: int, i: int, tex):
        if gen != self._gen or self.model is None:
            return
        if tex is not None:
            self.gl.add_texture(i, tex)
        elif all(c != "tex_format" for c, _n in self.model.meta["notes"]):
            self.model.meta["notes"].append(["tex_format", 0])
            self._refresh()

    # ---- BLEND ----
    def _show_preview(self, m: Model):
        """파일 안 그림을 먼저 보여 주고, Blender 가 있으면 이어서 3D 로 바꾼다"""
        self._slow.stop()
        self.model = m
        a = m.arr.get("preview")
        if a is not None:
            h, w = a.shape[:2]
            pm = QPixmap.fromImage(QImage(a.tobytes(), w, h, w * 4, QImage.Format_RGBA8888))
            self.preview.setPixmap(pm.scaled(384, 384, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.preview.show()
        self._refresh()
        if blend.find_blender() is None:
            self._status(*(() if a is not None else ("m3d.blend.none",)), "m3d.err.no_blender")
            self.failed.emit("no_blender")
        else:
            self._convert_blend()

    def _convert_blend(self):
        gen, src = self._gen, self.path
        try:
            dst = cache_dir() / decoders.cache_key(src, blend.CACHE_EXT)
        except OSError:
            return self._fail("missing")
        if not dst.is_file():
            self._since = time.monotonic()
            self._status("m3d.blend.busy")
            self._busy.start()
            self.convert.show()
            self._place()
        self._proc = "start"

        def run():
            def started(p):
                if gen == self._gen:
                    self._proc = p
                else:
                    p.kill()                 # 시작하는 사이에 다른 파일로 넘어갔다
            try:
                r = blend.convert(src, dst, started)
                if not r.meta.get("no_cache"):       # 캐시에 남기지 않은 결과에 빈 파일을 만들지 않게
                    dst.touch()
                    decoders.prune_cache(dst.parent, BLEND_CACHE, keep=dst)
            except ModelError as e:
                r = e
            except Exception as e:  # noqa: BLE001
                r = ModelError("blender_failed", str(e))
            if isinstance(r, ModelError):
                log(f"blend {'cancelled' if gen != self._gen else r.code}: {r.detail}")
            elif "stages" in r.meta:
                log(f"blend ok: {r.meta['stages']}")
            self._blend.emit(gen, r)

        self._thread = threading.Thread(target=run, name="oneview-blender", daemon=True)
        self._thread.start()

    def cancel_convert(self):
        if self._proc is None:
            return
        self._gen += 1                   # 늦게 오는 결과는 버린다
        self._stop_blend()
        self._status("m3d.blend.cancelled")

    @property
    def converting(self) -> bool:
        return self._proc is not None

    def _on_blend(self, gen: int, r):
        if gen != self._gen:
            return
        self._proc = None
        self._busy.stop()
        self.convert.hide()
        if isinstance(r, ModelError):
            self._fail(r.code)
            return
        r.meta["app"] = self.model.meta.get("app") if self.model is not None else None
        t = time.monotonic()
        self._show(r)
        if "stages" in r.meta:
            log(f"blend shown: {t - self._since:.1f} + {time.monotonic() - t:.1f}")       # 변환을 시작해 결과를 받기까지 + 화면에 올리기

    def _stop_blend(self):
        p, self._proc = self._proc, None
        self._busy.stop()
        self.convert.hide()
        if p is not None and p != "start":
            try:
                p.kill()
            except OSError:
                pass

    # ---- 동작 ----
    def _show_anims(self):
        names = [a["name"] or tr("m3d.clip", n=i + 1) for i, a in enumerate(self.model.meta["anims"])]
        self.clip_box.clear()
        self.clip_box.addItems(names)
        i = next((k for k, s in enumerate(names) if "idle" in s.lower()), 0)
        self.set_clip(i)
        self._refresh()

    def set_clip(self, i: int):
        self.clip_box.setCurrentIndex(i)
        self.gl.set_clip(i)
        self.gl.set_playing(True)

    def _pose_changed(self, sec: float):
        d = self.gl.duration
        if not self.seek.isSliderDown():
            self.seek.setValue(round(1000 * sec / d) if d else 0)
        self.time.setText(tr("m3d.info.sec", n=f"{sec:.2f} / {d:.2f}"))

    def _play_changed(self, on: bool):
        self.b_play.setIcon(icons.icon("pause" if on else "play"))
        self.b_play.setToolTip(AC.plain_tip(tr("m3d.pause" if on else "m3d.play"), tr("m3d.play.d"), AC.KM.first_key("play_pause")))

    # ---- 보기 설정(단추·메뉴·본 앱이 같이 쓴다) ----
    def set_mode(self, mode: str):
        self.mode_btns[mode].setChecked(True)
        self.mode_acts[mode].setChecked(True)
        self.gl.set_mode(mode)
        self.b_mode.setText(tr(f"m3d.mode.{mode}"))
        self.b_mode.setToolTip(AC.plain_tip(tr("m3d.mode"), tr(f"m3d.mode.{mode}.d"), AC.KM.first_key("m3d_shade")))
        self._place()

    def set_view(self, name: str):
        self.gl.set_view(name)

    def set_grid(self, on: bool):
        self.tools["grid"].setChecked(on)
        self.gl.set_grid(on)

    def set_spin(self, on: bool):
        self.tools["spin"].setChecked(on)
        self.gl.set_spin(on)

    def set_background(self, name: str):
        self.bg_btns[name].setChecked(True)
        self.gl.set_background(name)

    def grab_image(self) -> QImage:
        return self.gl.grab_image()

    def cycle_mode(self):
        self.set_mode(MODES[(MODES.index(self.gl.mode) + 1) % len(MODES)])

    def set_info(self, on: bool, user: bool = True):
        """user=True: 사용자가 직접 고른 것(좁아도 켠 대로 보인다)"""
        self.info_on = bool(on)
        self._info_forced = self.info_on and user
        self._apply_chrome()

    @property
    def info_shown(self) -> bool:
        return self.info_on and (self._info_forced or self.width() - self.info.width() >= NARROW)

    # ---- 전체 화면 ----
    def set_immersive(self, on: bool):
        """on: 3D 만 보이고 단추·정보는 set_chrome(True) 동안만. 정보 칸은 3D 위에 겹쳐 그림 크기가 바뀌지 않게 한다."""
        if on != self._immersive:
            self._immersive = on
            if on:
                self._lay.removeWidget(self.info)
                self.info.setAttribute(Qt.WA_NoMousePropagation)
            else:
                self._lay.addWidget(self.info)
        self.tools["left"].setVisible(not on)      # 전체 화면에는 접고 펼 왼쪽 창이 없다
        self.set_chrome(not on)

    def set_chrome(self, on: bool):
        self._chrome = bool(on)
        self._apply_chrome()

    def pointer_over_chrome(self) -> bool:
        p = QCursor.pos()
        return any(w.isVisible() and w.rect().contains(w.mapFromGlobal(p))
                   for w in (self.modes, self.bar, self.nav, self.anim, self.info, self.help_card, self.convert))

    def _apply_chrome(self):
        c, m = self._chrome, self.model
        for w in (self.modes, self.bar, self.nav):
            w.setVisible(c)
        self.info.setVisible(c and self.info_shown)
        self.tools["info"].setChecked(self.info_shown)
        self.anim.setVisible(c and m is not None and bool(m.meta["anims"]))
        self.note.setVisible(c and bool(self.note.text()))
        self.help_card.setVisible(c and self.tools["help"].isChecked())
        self._place()

    def _toggle_help(self, on: bool):
        self._apply_chrome()
        self.help_card.raise_()

    def _view_changed(self):
        self.gizmo.update()
        p = self.gl.cam.preset()
        self.view_box.setCurrentIndex(VIEWS.index(p) if p else -1)       # -1 = 「자유 시점」

    # ---- 메뉴 ----
    def build_menu(self) -> QMenu:
        m = QMenu(self)

        def act(menu, text, fn, on=None, group=None):
            a = QAction(text, menu)
            if on is not None:
                a.setCheckable(True)
                a.setChecked(on)
            if group is not None:
                group.addAction(a)
            a.triggered.connect(fn)
            menu.addAction(a)

        act(m, tr("m3d.fit"), lambda: self.gl.fit())
        act(m, tr("m3d.home"), lambda: self.gl.home())
        m.addSeparator()
        for title, prefix, items, now, fn in (("m3d.mode", "m3d.mode.", MODES, self.gl.mode, self.set_mode),
                                              ("m3d.view", "m3d.view.", VIEWS, self.gl.cam.preset(), self.set_view),
                                              ("m3d.bg", "m3d.bg.", ("dark", "mid", "light"), self.gl.bg, self.set_background)):
            sub = m.addMenu(tr(title))
            grp = QActionGroup(sub)
            for k in items:
                act(sub, tr(prefix + k), lambda _c=False, k=k, fn=fn: fn(k), k == now, grp)
        m.addSeparator()
        act(m, tr("m3d.grid"), self.set_grid, self.gl.grid)
        act(m, tr("m3d.spin"), self.set_spin, self.gl.spin)
        if self.menu_extra is not None:
            m.addSeparator()
            self.menu_extra(m)
        return m

    def _popup_menu(self, pos: QPoint):
        m = self.build_menu()
        m.aboutToHide.connect(m.deleteLater)
        m.popup(pos)

    # ---- 자리 ----
    def eventFilter(self, o, e):
        if o is self.gl and e.type() == QEvent.Resize:
            self._place()
        return False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_chrome()

    def _place(self):
        g, m = self.gl, 12
        W, H = g.width(), g.height()
        if self._immersive:
            self.info.setGeometry(self.width() - self.info.width(), 0, self.info.width(), self.height())
            self.info.raise_()
            if not self.info.isHidden():
                W -= self.info.width()
        # 동작 재생 줄: 좁으면 시각 글을 빼고 슬라이더·목록을 줄인다
        for narrow in (False, True):
            self.time.setVisible(not narrow)
            self.seek.setFixedWidth(70 if narrow else 170)
            self.clip_box.setMinimumWidth(80 if narrow else 150)
            self.clip_box.setMaximumWidth(120 if narrow else 260)
            self.anim.layout().activate()
            if self.anim.sizeHint().width() <= W - 2 * m:
                break
        narrow = W < NARROW              # 보기 방식 목록은 한 줄 단추로
        for w in (self.mode_head, *self.mode_btns.values()):
            w.setVisible(not narrow)
        self.b_mode.setVisible(narrow)
        self.modes.layout().activate()
        n = len(self.tools)              # 좁으면 단추 폭을 줄여 아래 단추 줄이 잘리지 않게
        side = max(20, min(28, (W - 2 * m - 8 - 2 * (n - 1)) // n))
        for b in self.tools.values():
            b.setFixedSize(side, 28)
        self.bar.layout().activate()
        for w in self._over:
            w.adjustSize()
        self.modes.move(m, m)
        self.bar.move(m, H - self.bar.height() - m)
        if self.bar.width() + self.nav.width() + 3 * m <= W:
            self.nav.move(W - self.nav.width() - m, H - self.nav.height() - m)
        else:                        # 좁으면 축 표시·시점 목록은 오른쪽 위로
            self.nav.move(max(self.modes.geometry().right() + m, W - self.nav.width() - m), m)
        self.help_card.move(m, self.bar.y() - self.help_card.height() - 8)
        free = (self.bar.geometry().right() + m, self.nav.x() - m)                       # 아래쪽 가운데에 남는 폭
        self.hint.setVisible(self._chrome and self.hint.width() <= free[1] - free[0] and self.model is not None and not self.model.meta.get("preview_only"))
        self.hint.move(max(free[0], min(free[1] - self.hint.width(), (W - self.hint.width()) // 2)), H - self.hint.height() - m)
        self.anim.move(max(m, (W - self.anim.width()) // 2), self.hint.y() - self.anim.height() - 10)
        for w in (self.bar, self.nav):             # 가운데에 두면 겹칠 때는 그 위로
            if self.anim.geometry().intersects(w.geometry()):
                self.anim.move(self.anim.x(), w.y() - self.anim.height() - 8)
        self.note.move(max(self.modes.geometry().right() + m, (W - self.note.width()) // 2), m)
        self.preview.move((W - self.preview.width()) // 2, (H - self.preview.height()) // 2 - 20)
        self.status.move((W - self.status.width()) // 2, self.preview.geometry().bottom() + 14 if self.preview.isVisible() else (H - self.status.height()) // 2)
        self.convert.move((W - self.convert.width()) // 2, self.status.geometry().bottom() + 8)
        # 3D 는 위의 목록·알림과 아래 막대 사이에 놓는다(전체 화면은 얹은 것이 잠깐이라 화면 전체)
        top = bottom = 0
        if not self._immersive:
            top = max((w.geometry().bottom() for w in (self.modes, self.note) if not w.isHidden()), default=0)
            bottom = H - min((w.y() for w in (self.bar, self.anim) if not w.isHidden()), default=H)
        g.set_insets(top, bottom)
