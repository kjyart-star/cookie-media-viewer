"""보드 드로잉: 획(벡터) · 빈 곳 획을 담는 층 · 실행 취소 · 마우스/펜 입력 · 그리기 도구 줄.

- 획의 점·굵기는 주인(owner)의 좌표로 둔다. 그림 항목이면 「중심 원점, 보이는 높이 = UNIT, 뒤집기 전」 좌표라
  이동·크기·회전·뒤집기·복제를 그대로 따라간다. 빈 곳에서 시작한 획(InkLayer)은 장면 좌표.
- 주인 = `.strokes`(list) 와 `.ink_changed(added=None)` 를 가진 것(BoardItem, InkLayer).
- 부드럽게: 화면에서 MIN_STEP px 넘게 움직인 점만 받아 점 사이 중점을 잇는 2차 곡선. 그리는 중과 손을 뗀 뒤의 모양이 같다.
"""
from __future__ import annotations

import html
import math
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QIcon, QImage, QInputDevice, QPainter, QPainterPath, QPen, QPixmap,
                           QTransform, QUndoCommand)
from PySide6.QtWidgets import QGraphicsItem, QHBoxLayout, QToolButton, QWidget

from . import actions as AC
from . import icons, theme
from .i18n import tr

UNIT = 1000.0                               # 그림에 붙은 획: 그림의 보이는 높이 = 1000
MIN_STEP = 2.0                              # 점을 새로 받는 최소 화면 거리(px)
TOOLS = ("pen", "marker", "hl", "eraser")
TOOL_AID = {"pen": "board_draw_pen", "marker": "board_draw_marker", "hl": "board_draw_hl", "eraser": "board_draw_eraser"}
TOOL_ICON = {"pen": "pen", "marker": "marker", "hl": "highlighter", "eraser": "eraser"}
COLORS = (("red", "#ff4d4f"), ("orange", "#ff9429"), ("yellow", "#ffe13a"), ("green", "#34c759"),
          ("blue", "#2f86ff"), ("white", "#ffffff"), ("black", "#000000"))
WIDTHS = {"pen": (2.0, 3.5, 6.0), "marker": (8.0, 14.0, 22.0), "hl": (14.0, 22.0, 34.0)}   # 그릴 때의 화면 px
ERASER_R = (8.0, 14.0, 26.0)                # 지우개 반지름(화면 px)
HL_ALPHA = 100
MAX_POINTS = 100_000                        # 파일에서 읽는 획 하나의 점 수 상한
CACHE_MIN = 150                             # 한 주인의 획이 이만큼 되면 그림판 캐시를 쓴다
SHARPEN_MS = 120                            # 확대·축소를 멈춘 뒤 다시 그리기까지

PREFS = {"tool": "pen", "color": 0, "width": 1}


def load_prefs(cfg):
    if cfg is None:
        return
    t = str(cfg.value("board_draw_tool", "pen"))
    PREFS["tool"] = t if t in TOOLS else "pen"
    for k, n, d in (("color", len(COLORS), 0), ("width", 3, 1)):
        try:
            v = int(cfg.value(f"board_draw_{k}", d))
        except (TypeError, ValueError):
            v = d
        PREFS[k] = v if 0 <= v < n else d


# ================= 획 =================
def _pressure_k(pr: float) -> float:
    return 0.35 + 1.3 * pr                  # 필압 0.5 = 고른 굵기


class Stroke:
    """바꾸지 않는 값처럼 쓴다(그리는 중의 획만 set_points). 복제한 항목은 같은 Stroke 를 함께 가리킨다."""

    __slots__ = ("tool", "color", "w", "pts", "_path", "_rect", "_poly")

    def __init__(self, tool: str, color: str, w: float, pts):
        self.tool, self.color, self.w = tool, color, w
        self.set_points(pts)

    def set_points(self, pts):
        self.pts = list(pts)                # (x, y) 또는 (x, y, 필압)
        self._path = self._rect = self._poly = None

    @property
    def pressured(self) -> bool:
        return self.tool != "hl" and len(self.pts[0]) == 3

    def path(self) -> QPainterPath:
        if self._path is None:
            q = [QPointF(p[0], p[1]) for p in self.pts]
            path = QPainterPath(q[0])
            for i in range(1, len(q) - 1):
                path.quadTo(q[i], (q[i] + q[i + 1]) / 2)
            path.lineTo(q[-1])
            self._path = path
        return self._path

    def rect(self) -> QRectF:
        if self._rect is None:
            m = self.w * (_pressure_k(1.0) if self.pressured else 1.0) / 2 + self.w * 0.1
            xs, ys = [p[0] for p in self.pts], [p[1] for p in self.pts]
            self._rect = QRectF(min(xs) - m, min(ys) - m, max(xs) - min(xs) + 2 * m, max(ys) - min(ys) + 2 * m)
        return self._rect

    def paint(self, p: QPainter):
        col = QColor(self.color)
        if self.tool == "hl":
            col.setAlpha(HL_ALPHA)          # 한 획은 한 번에 칠하므로 겹쳐도 진해지지 않는다
        x0, y0 = self.pts[0][0], self.pts[0][1]
        if all(q[0] == x0 and q[1] == y0 for q in self.pts):        # 점 하나(길이 0 인 선은 Qt 가 안 그린다)
            r = self.w / 2 * (_pressure_k(self.pts[0][2]) if self.pressured else 1.0)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(x0, y0), r, r)
            return
        pen = QPen(col, self.w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        if not self.pressured:
            p.strokePath(self.path(), pen)
            return
        # 필압: 곡선 토막마다 굵기를 바꿔 긋는다(불투명 색이라 겹침이 보이지 않는다)
        q = self.pts
        a = QPointF(q[0][0], q[0][1])
        for i in range(1, len(q)):
            c = QPointF(q[i][0], q[i][1])
            b = (c + QPointF(q[i + 1][0], q[i + 1][1])) / 2 if i < len(q) - 1 else c
            seg = QPainterPath(a)
            seg.quadTo(c, b)
            pen.setWidthF(self.w * _pressure_k((q[i - 1][2] + q[i][2]) / 2))
            p.strokePath(seg, pen)
            a = b

    def hit(self, x: float, y: float, r: float) -> bool:
        """(x, y) 반지름 r 인 원이 획에 닿는가"""
        reach = r + self.w / 2
        if not self.rect().adjusted(-r, -r, r, r).contains(x, y):
            return False
        if self._poly is None:
            polys = self.path().toSubpathPolygons()
            self._poly = [(v.x(), v.y()) for poly in polys for v in poly] or [(self.pts[0][0], self.pts[0][1])]
        poly = self._poly
        if len(poly) == 1:
            return math.hypot(x - poly[0][0], y - poly[0][1]) <= reach
        for (ax, ay), (bx, by) in zip(poly, poly[1:]):
            dx, dy = bx - ax, by - ay
            d2 = dx * dx + dy * dy
            t = 0.0 if d2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / d2))
            if math.hypot(x - ax - t * dx, y - ay - t * dy) <= reach:
                return True
        return False

    # ---- 파일 ----
    def to_json(self) -> dict:
        return {"tool": self.tool, "color": self.color, "w": round(self.w, 4), "pts": [list(q) for q in self.pts]}

    @staticmethod
    def from_json(d) -> "Stroke | None":
        """깨진 획은 None(그 획만 건너뛴다)"""
        try:
            tool, color, w = d["tool"], str(d["color"]), float(d["w"])
            pts = [tuple(float(v) for v in q) for q in d["pts"]]
            n = len(pts[0])
            if tool not in WIDTHS or not QColor.isValidColorName(color) or not 0 < w < 1e7 or len(pts) > MAX_POINTS \
                    or n not in (2, 3) or any(len(q) != n or not all(abs(v) < 1e8 for v in q) for q in pts):
                return None
        except (KeyError, TypeError, ValueError, IndexError, OverflowError):
            return None
        return Stroke(tool, color, w, pts)


def strokes_from_json(rows) -> list[Stroke]:
    if not isinstance(rows, list):
        return []
    return [s for s in map(Stroke.from_json, rows) if s is not None]


def union_rect(strokes) -> QRectF:
    r = QRectF()
    for s in strokes:
        r = r.united(s.rect())
    return r


def paint_strokes(p: QPainter, strokes, visible: QRectF | None = None):
    """획 좌표로 맞춰 둔 painter 에 긋는다. visible(획 좌표) 밖의 획은 건너뛴다."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    for s in strokes:
        if visible is None or visible.intersects(s.rect()):
            s.paint(p)
    p.restore()


class InkCache:
    """획이 많은 주인의 그림판 캐시: 같은 배율에서 옮길 때는 찍어 둔 것을 붙이기만 한다. 배율이 바뀌는 동안에는
    늘려 붙이고, 멈추면 다시 그린다. 획이 CACHE_MIN 보다 적으면 그냥 바로 그린다."""

    def __init__(self):
        self.img: QImage | None = None
        self.key = self.lin = self.rect = self.seen = None
        self.since = 0.0

    def paint(self, p: QPainter, owner, widget, unit_rect: QRectF, visible: QRectF):
        """p 는 획 좌표. 그리는 중인 획(owner.live)은 캐시에 넣지 않고 위에 바로 긋는다."""
        live = owner.live
        if widget is None or len(owner.strokes) < CACHE_MIN:
            self.img = None
            paint_strokes(p, owner.strokes, visible)
            return
        t = p.worldTransform()
        lin = (t.m11(), t.m12(), t.m21(), t.m22())
        o = QPointF(t.dx(), t.dy())
        to_px = QTransform(*lin, 0, 0)
        full = to_px.mapRect(unit_rect)
        need = QRectF(widget.rect()).translated(-o).intersected(full)
        if not need.isEmpty():
            dpr = widget.devicePixelRatioF()
            k = self._usable(owner.ink_ver, dpr, lin, need, widget)
            if k is None:
                self._render(owner, live, dpr, lin, need, full, widget)
                k = 1.0
            p.save()
            p.resetTransform()
            p.setRenderHint(QPainter.SmoothPixmapTransform, k != 1.0)
            r = self.rect
            if k == 1.0:
                p.drawImage(o + r.topLeft(), self.img)
            else:
                p.drawImage(QRectF(o + r.topLeft() * k, r.size() * k), self.img)
            p.restore()
        if live is not None:
            paint_strokes(p, [live])

    def _usable(self, ver, dpr, lin, need, widget) -> float | None:
        """찍어 둔 것을 몇 배로 붙이면 되는가. 다시 그려야 하면 None"""
        if self.img is None or self.key != (ver, dpr):
            return None
        i = max(range(4), key=lambda j: abs(self.lin[j]))
        k = lin[i] / self.lin[i]
        if not 0.5 <= k <= 2.0 or any(abs(a - k * b) > 1e-7 * max(1.0, abs(a)) for a, b in zip(lin, self.lin)):
            return None
        r = QRectF(self.rect.topLeft() * k, self.rect.size() * k).adjusted(-2, -2, 2, 2)
        if not r.contains(need):
            return None
        if abs(k - 1) < 1e-9:
            return 1.0
        now = time.monotonic()
        if lin != self.seen:
            self.seen, self.since = lin, now
        if now - self.since > SHARPEN_MS / 1000:
            return None
        QTimer.singleShot(SHARPEN_MS + 20, widget, widget.update)
        return k

    def _render(self, owner, live, dpr, lin, need, full, widget):
        mx, my = widget.width() * 0.25, widget.height() * 0.25
        r = QRectF(need.adjusted(-mx, -my, mx, my).intersected(full).toAlignedRect())
        img = QImage(max(1, math.ceil(r.width() * dpr)), max(1, math.ceil(r.height() * dpr)), QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.transparent)
        q = QPainter(img)
        tr_ = QTransform(*lin, -r.x(), -r.y())
        q.setTransform(tr_)
        inv, _ok = tr_.inverted()
        paint_strokes(q, [s for s in owner.strokes if s is not live], inv.mapRect(QRectF(0, 0, r.width(), r.height())))
        q.end()
        self.img, self.key, self.lin, self.rect, self.seen = img, (owner.ink_ver, dpr), lin, r, lin


class InkLayer(QGraphicsItem):
    """빈 곳에서 시작한 획들(장면 좌표). 모든 그림 위에 있고, 선택·클릭 대상이 아니다. 획이 있을 때만 장면에 넣는다."""

    def __init__(self, scene):
        super().__init__()
        self._scene = scene
        self.strokes: list[Stroke] = []
        self._rect = QRectF()
        self.live: Stroke | None = None     # 긋는 중인 획
        self.ink_ver = 0                    # 캐시를 버릴 때를 알리는 번호
        self.cache = InkCache()
        self.setZValue(1e12)
        self.setFlag(QGraphicsItem.ItemUsesExtendedStyleOption, True)
        self.setAcceptedMouseButtons(Qt.NoButton)

    def ink_changed(self, added: Stroke | None = None):
        self.prepareGeometryChange()
        self.ink_ver += added is None
        self._rect = self._rect.united(added.rect()) if added is not None else union_rect(self.strokes)
        if self.strokes and self.scene() is None:
            self._scene.addItem(self)
        elif not self.strokes and self.scene() is not None:
            self._scene.removeItem(self)
        self.update()

    def boundingRect(self) -> QRectF:
        return self._rect

    def shape(self) -> QPainterPath:
        return QPainterPath()

    def paint(self, p: QPainter, opt, widget=None):
        self.cache.paint(p, self, widget, self._rect, opt.exposedRect)


# ================= 실행 취소 =================
class InkCmd(QUndoCommand):
    """rows = [(주인, 자리, 획)]. add 면 더하기, 아니면 지우기(rows 는 지운 순서)."""

    def __init__(self, board, rows, add: bool, text: str, done: bool = False):
        super().__init__(text)
        self.b, self.rows, self.add = board, rows, add
        self._skip = done                   # 지우개는 끄는 동안 이미 지웠다

    def _insert(self, rows):
        for owner, i, s in rows:
            owner.strokes.insert(i, s)
            owner.ink_changed()

    def _remove(self, rows):
        for owner, _i, s in rows:
            if s in owner.strokes:
                owner.strokes.remove(s)
                owner.ink_changed()

    def redo(self):
        if self._skip:
            self._skip = False
        else:
            self._insert(self.rows) if self.add else self._remove(self.rows)
        self.b._after_change()

    def undo(self):
        self._remove(self.rows) if self.add else self._insert(list(reversed(self.rows)))
        self.b._after_change()


# ================= 입력(한 번 끌기) =================
class Gesture:
    """누름~뗌 하나: 획 하나를 긋거나 지우개 한 번."""

    def __init__(self, board, view_pos: QPointF, pressure: float | None):
        self.b = board
        self.view = board.view
        self.erasing = PREFS["tool"] == "eraser"
        self.rows: list = []
        self.last = view_pos
        if self.erasing:
            self._erase(view_pos, view_pos)
            return
        it = self.view.itemAt(view_pos.toPoint())
        self.owner = it if it is not None and hasattr(it, "frame_rect") else board.ink
        tool = PREFS["tool"]
        w = WIDTHS[tool][PREFS["width"]] / max(self.view.zoom, 1e-9)
        if self.owner is not board.ink:
            w *= UNIT / self.owner.dims()[1]
        self.pts = [self._point(view_pos, pressure)]
        self.kept = view_pos
        self.stroke = Stroke(tool, COLORS[PREFS["color"]][1], w, self.pts)
        self.owner.live = self.stroke
        self.owner.strokes.append(self.stroke)
        self.owner.ink_changed(self.stroke)

    def _scene(self, v: QPointF) -> QPointF:
        inv, _ok = self.view.viewportTransform().inverted()
        return inv.map(v)                   # mapToScene(QPoint) 와 달리 소수점 좌표를 버리지 않는다

    def _point(self, v: QPointF, pressure) -> tuple:
        s = self._scene(v)
        if self.owner is self.b.ink:
            q = (round(s.x(), 3), round(s.y(), 3))
        else:
            it = self.owner
            m = it.mapFromScene(s)
            k = UNIT / it.dims()[1]
            q = (round(m.x() * k * (-1 if it.fx else 1), 2), round(m.y() * k * (-1 if it.fy else 1), 2))
        return q if pressure is None else (*q, round(pressure, 3))

    def move(self, v: QPointF, pressure: float | None, straight: bool):
        if self.erasing:
            self._erase(self.last, v)
            self.last = v
            return
        cur = self._point(v, pressure)
        if straight:                        # Shift: 처음과 지금을 잇는 직선
            del self.pts[1:]
            self.kept = v
            pts = [self.pts[0], cur]
        else:
            if math.hypot(v.x() - self.kept.x(), v.y() - self.kept.y()) >= MIN_STEP:
                self.pts.append(cur)
                self.kept = v
                pts = self.pts
            else:
                pts = [*self.pts, cur]
        self.stroke.set_points(pts)
        self.owner.ink_changed(self.stroke)

    def _erase(self, a: QPointF, c: QPointF):
        r_px = ERASER_R[PREFS["width"]]
        n = max(1, math.ceil(math.hypot(c.x() - a.x(), c.y() - a.y()) / (r_px * 0.5)))
        r = r_px / max(self.view.zoom, 1e-9)
        owners = [o for o in (*self.b.items(), self.b.ink) if o.strokes]
        for i in range(n + 1):
            s = self._scene(a + (c - a) * (i / n))
            for o in owners:
                if o is self.b.ink:
                    x, y, rr = s.x(), s.y(), r
                else:
                    m = o.mapFromScene(s)
                    k = UNIT / o.dims()[1]
                    x, y, rr = m.x() * k * (-1 if o.fx else 1), m.y() * k * (-1 if o.fy else 1), r * k
                gone = [st for st in o.strokes if st.hit(x, y, rr)]
                for st in gone:
                    j = o.strokes.index(st)
                    del o.strokes[j]
                    self.rows.append((o, j, st))
                if gone:
                    o.ink_changed()

    def finish(self):
        if self.erasing:
            if self.rows:
                self.b.undo.push(InkCmd(self.b, self.rows, False, tr("board.cmd.erase"), done=True))
            return
        o, s = self.owner, self.stroke
        o.live = None
        o.strokes.remove(s)
        o.ink_changed()
        self.b.undo.push(InkCmd(self.b, [(o, len(o.strokes), s)], True, tr("board.cmd.draw")))


def event_pressure(e) -> float | None:
    """태블릿 펜의 필압(0~1). 필압을 못 재는 장치면 None(일정 굵기)"""
    dev = e.pointingDevice()
    if dev is None or not dev.capabilities() & QInputDevice.Capability.Pressure:
        return None
    return max(0.0, min(1.0, e.pressure()))


def brush_cursor(dpr: float) -> QCursor:
    """펜 굵기 / 지우개 크기 동그라미"""
    tool, lv = PREFS["tool"], PREFS["width"]
    d = 2 * ERASER_R[lv] if tool == "eraser" else max(WIDTHS[tool][lv], 4.0)
    size = int(math.ceil(d)) + 4
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QPointF(size / 2, size / 2)
    if tool != "eraser":
        col = QColor(COLORS[PREFS["color"]][1])
        col.setAlpha(120)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(c, d / 2, d / 2)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(0, 0, 0, 200), 1))
    p.drawEllipse(c, d / 2 + 1, d / 2 + 1)
    p.setPen(QPen(QColor(255, 255, 255, 230), 1))
    p.drawEllipse(c, d / 2, d / 2)
    p.end()
    return QCursor(pm, size // 2, size // 2)


TABLET_EVENTS = (QEvent.TabletPress, QEvent.TabletMove, QEvent.TabletRelease)


# ================= 도구 줄 =================
def _dot_icon(color: str, d: float, ring: bool = False) -> QIcon:
    pm = QPixmap(36, 36)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(theme.FG_DIM), 1) if ring else Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(9, 9), d / 2, d / 2)
    p.end()
    return QIcon(pm)


def _btn(w: int, h: int = 24) -> QToolButton:
    b = QToolButton()
    b.setFocusPolicy(Qt.NoFocus)
    b.setCheckable(True)
    b.setFixedSize(w, h)
    b.setIconSize(QSize(18, 18))
    return b


class DrawBar(QWidget):
    """「그리기」를 켠 동안 보이는 한 줄: 도구 4 · 색 7 · 굵기 3 · 모두 지우기"""

    def __init__(self, board):
        super().__init__(board)
        self.board = board
        self.setStyleSheet(
            "QToolButton { border: 1px solid transparent; border-radius: 4px; }"
            f"QToolButton:checked {{ background: rgba(232,163,61,56); border-color: {theme.ACCENT}; }}")
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 0, 10, 6)
        h.setSpacing(2)
        self.tools, self.colors, self.widths = {}, [], []
        for t in TOOLS:
            b = _btn(28)
            b.setIcon(icons.icon(TOOL_ICON[t]))
            b.clicked.connect(lambda _c=False, t=t: board.set_tool(t))
            h.addWidget(b)
            self.tools[t] = b
        h.addSpacing(10)
        for i, (_n, c) in enumerate(COLORS):
            b = _btn(22)
            b.setIcon(_dot_icon(c, 13, ring=c == "#000000"))
            b.clicked.connect(lambda _c=False, i=i: board.set_color(i))
            h.addWidget(b)
            self.colors.append(b)
        h.addSpacing(10)
        for i, d in enumerate((4, 8, 13)):
            b = _btn(24)
            b.setIcon(_dot_icon(theme.FG, d))
            b.clicked.connect(lambda _c=False, i=i: board.set_width(i))
            h.addWidget(b)
            self.widths.append(b)
        h.addSpacing(10)
        self.b_clear = _btn(28)
        self.b_clear.setCheckable(False)
        self.b_clear.setIcon(icons.icon("trash"))
        self.b_clear.clicked.connect(lambda _c=False: board.clear_ink())
        h.addWidget(self.b_clear)
        h.addStretch(1)

    def retranslate(self):
        for t, b in self.tools.items():
            b.setToolTip(AC.tip(TOOL_AID[t]))
        for (n, _c), b in zip(COLORS, self.colors):
            b.setToolTip(html.escape(f'{tr("board.color")}: {tr(f"board.color.{n}")}'))
        keys = ("board_draw_thinner", "board_draw_thicker")
        for i, b in enumerate(self.widths):
            k = " / ".join(x for x in (AC.KM.first_key(a) for a in keys) if x)
            b.setToolTip(html.escape(tr("board.width", n=i + 1) + (f" ({k})" if k else "")))
        self.b_clear.setToolTip(AC.tip("board_draw_clear"))

    def sync(self):
        for t, b in self.tools.items():
            b.setChecked(PREFS["tool"] == t)
        for i, b in enumerate(self.colors):
            b.setChecked(PREFS["color"] == i)
        for i, b in enumerate(self.widths):
            b.setChecked(PREFS["width"] == i)
        self.b_clear.setEnabled(self.board.has_ink())
