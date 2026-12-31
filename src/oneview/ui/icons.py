"""직접 그린 단순 도형 아이콘(QPainter). 18x18 격자 기준."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

from . import theme

N = 18


def _poly(*pts):
    return QPolygonF([QPointF(x, y) for x, y in pts])


def _tri_r(p, x, w=8):  # 오른쪽을 향한 삼각형(x 에서 시작)
    p.drawPolygon(_poly((x, 3), (x + w, 9), (x, 15)))


def _tri_l(p, x, w=8):  # 왼쪽을 향한 삼각형(x 가 오른쪽 끝)
    p.drawPolygon(_poly((x, 3), (x - w, 9), (x, 15)))


def _frame(p):
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(2, 3.5, 14, 11), 1, 1)


def _play(p): _tri_r(p, 5, 10)
def _pause(p): p.drawRect(QRectF(4, 3, 3.5, 12)); p.drawRect(QRectF(10.5, 3, 3.5, 12))
def _step_fwd(p): p.drawRect(QRectF(12.5, 3, 2.5, 12)); _tri_r(p, 3, 8)
def _step_back(p): p.drawRect(QRectF(3, 3, 2.5, 12)); _tri_l(p, 15, 8)
def _last(p): p.drawRect(QRectF(13.5, 3, 2.5, 12)); _tri_r(p, 2, 6); _tri_r(p, 7.5, 6)
def _first(p): p.drawRect(QRectF(2, 3, 2.5, 12)); _tri_l(p, 16, 6); _tri_l(p, 10.5, 6)


def _loop(p, mark=None):
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(2.5, 4.5, 13, 9), 40 * 16, 280 * 16)
    p.setBrush(p.pen().color())
    p.drawPolygon(_poly((12.5, 2.5), (16.5, 5.5), (12, 7)))
    if mark:
        f = p.font()
        f.setPixelSize(8)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(6, 5.5, 6, 7), Qt.AlignCenter, mark)


def _pingpong(p):
    """앞뒤 반복: 양쪽에 화살촉이 있는 가로 화살표"""
    p.drawLine(QPointF(5.5, 9), QPointF(12.5, 9))
    p.setBrush(p.pen().color())
    p.drawPolygon(_poly((1.5, 9), (6, 5.5), (6, 12.5)))
    p.drawPolygon(_poly((16.5, 9), (12, 5.5), (12, 12.5)))


def _in_order(p):
    """순서대로 재생: 목록 세 줄과 아래 화살표"""
    for y in (4, 9, 14):
        p.drawLine(QPointF(2.5, y), QPointF(9, y))
    p.drawLine(QPointF(13.5, 3), QPointF(13.5, 12))
    p.setBrush(p.pen().color())
    p.drawPolygon(_poly((10.5, 10.5), (16.5, 10.5), (13.5, 15.5)))


def _speaker(p):
    p.drawPolygon(_poly((2.5, 7), (5.5, 7), (9.5, 3.5), (9.5, 14.5), (5.5, 11), (2.5, 11)))


def _volume(p):
    _speaker(p)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(8, 6, 4, 6), -60 * 16, 120 * 16)
    p.drawArc(QRectF(8, 3.5, 8, 11), -60 * 16, 120 * 16)


def _mute(p):
    _speaker(p)
    p.drawLine(QPointF(12, 6.5), QPointF(16.5, 11.5))
    p.drawLine(QPointF(16.5, 6.5), QPointF(12, 11.5))


def _fullscreen(p):
    p.setBrush(Qt.NoBrush)
    for sx, sy in ((2.5, 2.5), (15.5, 2.5), (2.5, 15.5), (15.5, 15.5)):
        dx, dy = (1 if sx < 9 else -1), (1 if sy < 9 else -1)
        p.drawPolyline(_poly((sx, sy + 4.5 * dy), (sx, sy), (sx + 4.5 * dx, sy)))


def _panel(p):
    _frame(p)
    p.setBrush(p.pen().color())
    p.drawRect(QRectF(2, 3.5, 5, 11))


def _color(p):
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(2.5, 2.5, 13, 13))
    path = QPainterPath()
    path.moveTo(9, 2.5)
    path.arcTo(QRectF(2.5, 2.5, 13, 13), 90, 180)
    path.closeSubpath()
    p.fillPath(path, p.pen().color())


def _browser(p):
    p.setBrush(Qt.NoBrush)
    for x in (2.5, 10.0):
        for y in (2.5, 10.0):
            p.drawRoundedRect(QRectF(x, y, 5.5, 5.5), 1, 1)


def _folder(p):
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    path.moveTo(2, 4.5)
    path.lineTo(7, 4.5)
    path.lineTo(8.5, 6.5)
    path.lineTo(16, 6.5)
    path.lineTo(16, 14.5)
    path.lineTo(2, 14.5)
    path.closeSubpath()
    p.drawPath(path)


def _drive(p):
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(2, 6, 14, 7), 1.5, 1.5)
    p.drawPoint(QPointF(13, 9.5))
    p.drawLine(QPointF(4.5, 9.5), QPointF(9, 9.5))


def _cloud(p):
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    path.moveTo(5, 13.5)
    path.arcTo(QRectF(1.5, 8, 6, 5.5), 270, -180)
    path.arcTo(QRectF(4, 3.5, 7.5, 7.5), 180, -150)
    path.arcTo(QRectF(8.5, 6, 7, 7.5), 90, -180)
    path.closeSubpath()
    p.drawPath(path)


def _vm_list(p):
    for y in (4, 9, 14):
        p.drawLine(QPointF(3, y), QPointF(15, y))


def _vm_small(p):
    p.setBrush(Qt.NoBrush)
    for x in (2.5, 10.0):
        for y in (2.5, 10.0):
            p.drawRect(QRectF(x, y, 5.5, 5.5))


def _vm_large(p):
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(3, 3, 12, 12))


def _star(p):
    p.setBrush(Qt.NoBrush)
    import math
    pts = []
    for i in range(10):
        r = 7 if i % 2 == 0 else 3
        a = -math.pi / 2 + i * math.pi / 5
        pts.append((9 + r * math.cos(a), 9.5 + r * math.sin(a)))
    p.drawPolygon(_poly(*pts))


def _swap(p):
    p.setBrush(Qt.NoBrush)
    p.drawLine(QPointF(3, 6), QPointF(15, 6))
    p.drawPolyline(_poly((12, 3), (15, 6), (12, 9)))
    p.drawLine(QPointF(3, 12), QPointF(15, 12))
    p.drawPolyline(_poly((6, 9), (3, 12), (6, 15)))


def _link(p):
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(1.5, 6.5, 8, 5), 2.5, 2.5)
    p.drawRoundedRect(QRectF(8.5, 6.5, 8, 5), 2.5, 2.5)


def _l_single(p): _frame(p)
def _l_side(p): _frame(p); p.drawLine(QPointF(9, 3.5), QPointF(9, 14.5))
def _l_stack(p): _frame(p); p.drawLine(QPointF(2, 9), QPointF(16, 9))
def _l_quad(p): _frame(p); p.drawLine(QPointF(9, 3.5), QPointF(9, 14.5)); p.drawLine(QPointF(2, 9), QPointF(16, 9))


def _l_wipe(p):
    _frame(p)
    c = QColor(p.pen().color())
    c.setAlpha(110)
    p.fillRect(QRectF(2.5, 4, 6, 10), c)
    p.drawLine(QPointF(9, 2), QPointF(9, 16))


def _l_diff(p):
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(2, 4.5, 9, 9))
    p.drawEllipse(QRectF(7, 4.5, 9, 9))


def _l_overlay(p):
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(2, 3, 10, 9))
    p.drawRect(QRectF(6, 7, 10, 8))


def _camera(p):
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(2, 5.5, 14, 9.5), 1.5, 1.5)
    p.drawPolyline(_poly((5.5, 5.5), (6.8, 3), (11.2, 3), (12.5, 5.5)))
    p.drawEllipse(QPointF(9, 10.2), 2.8, 2.8)


def _copy(p):
    """겹친 종이 두 장(세로, 앞장은 귀 접힘) — 가로 사각형 둘인 「겹치기」와 다르게"""
    p.setBrush(Qt.NoBrush)
    p.drawPolyline(_poly((4, 13), (3, 13), (3, 2), (11, 2), (11, 3)))
    p.drawPolygon(_poly((6, 5), (12, 5), (15, 8), (15, 16), (6, 16)))
    p.drawPolyline(_poly((11.8, 5), (11.8, 8.2), (15, 8.2)))


def _refresh(p):
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(3, 3, 12, 12), 40 * 16, 280 * 16)
    p.setBrush(p.pen().color())
    p.drawPolygon(_poly((12.5, 1.5), (15.5, 5.5), (10.5, 5.8)))


def _home(p):
    p.setBrush(Qt.NoBrush)
    p.drawPolyline(_poly((2, 9), (9, 2.5), (16, 9)))
    p.drawPolyline(_poly((4, 8), (4, 15.5), (14, 15.5), (14, 8)))


def _computer(p):
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(3.5, 3.5, 11, 8), 1, 1)
    p.drawLine(QPointF(1.5, 14.5), QPointF(16.5, 14.5))


def _eye(p):
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    path.moveTo(1.5, 9)
    path.quadTo(9, 1.5, 16.5, 9)
    path.quadTo(9, 16.5, 1.5, 9)
    p.drawPath(path)
    p.drawEllipse(QPointF(9, 9), 2.3, 2.3)


def _eye_off(p):
    _eye(p)
    p.drawLine(QPointF(3, 15.5), QPointF(15, 2.5))


def _trash(p):
    p.drawLine(QPointF(3, 5), QPointF(15, 5))
    p.drawLine(QPointF(7, 3), QPointF(11, 3))
    p.drawPolyline([QPointF(4.5, 5), QPointF(5.5, 15.5), QPointF(12.5, 15.5), QPointF(13.5, 5)])


# ---- 보드: 되돌리기·그리기 ----
def _undo(p):
    path = QPainterPath()
    path.moveTo(3.5, 7)
    path.lineTo(11, 7)
    path.cubicTo(17, 7, 17, 14.5, 11, 14.5)
    path.lineTo(7, 14.5)
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.drawPolyline([QPointF(6.5, 4), QPointF(3.5, 7), QPointF(6.5, 10)])


def _redo(p):
    p.translate(18, 0)
    p.scale(-1, 1)
    _undo(p)


def _pen(p):
    p.setBrush(Qt.NoBrush)
    p.drawPolygon(_poly((3, 15), (4, 11), (12.5, 2.5), (15.5, 5.5), (7, 14)))
    p.drawLine(QPointF(11, 4), QPointF(14, 7))


def _marker(p):
    p.setBrush(Qt.NoBrush)
    p.drawPolygon(_poly((5, 9.5), (11.5, 3), (15, 6.5), (8.5, 13)))
    p.setBrush(p.pen().color())
    p.drawPolygon(_poly((5, 9.5), (8.5, 13), (5.5, 14), (4, 12.5)))
    p.drawLine(QPointF(9, 16), QPointF(15.5, 16))


def _highlighter(p):
    p.setBrush(Qt.NoBrush)
    p.drawPolygon(_poly((6, 7.5), (11, 2.5), (15.5, 7), (10.5, 12)))
    p.drawPolyline([QPointF(6, 7.5), QPointF(4, 12), QPointF(6, 14), QPointF(10.5, 12)])
    p.fillRect(QRectF(2, 15, 14, 2), p.pen().color())


def _eraser(p):
    p.setBrush(Qt.NoBrush)
    p.drawPolygon(_poly((2.5, 11.5), (10, 3.5), (15.5, 8.5), (9, 15.5), (6, 15.5)))
    p.drawLine(QPointF(6, 7.8), QPointF(11.7, 12.6))
    p.drawLine(QPointF(9, 15.5), QPointF(15.5, 15.5))


# ---- 간략히 보기: 전체 화면(네 모서리)과 다르게 창 그림으로 ----
def _compact(p):
    """영상만 남은 창: 둥근 창 가득 재생 삼각형"""
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(2, 3.5, 14, 11), 3, 3)
    p.setBrush(p.pen().color())
    p.drawPolygon(_poly((7.2, 6.3), (11.8, 9), (7.2, 11.7)))


def _compact_exit(p):
    """보통 창으로: 제목 줄과 아래 막대가 있는 창"""
    _frame(p)
    p.setBrush(p.pen().color())
    p.drawRect(QRectF(2, 3.5, 14, 2.5))
    p.drawRect(QRectF(2, 12, 14, 2.5))


# ---- 3D 보기 ----
def _cube(p):
    p.setBrush(Qt.NoBrush)
    p.drawPolygon(_poly((9, 2), (15.5, 5.5), (15.5, 12.5), (9, 16), (2.5, 12.5), (2.5, 5.5)))
    p.drawPolyline([QPointF(2.5, 5.5), QPointF(9, 9), QPointF(15.5, 5.5)])
    p.drawLine(QPointF(9, 9), QPointF(9, 16))


def _plus(p):
    p.drawLine(QPointF(9, 3.5), QPointF(9, 14.5))
    p.drawLine(QPointF(3.5, 9), QPointF(14.5, 9))


def _minus(p):
    p.drawLine(QPointF(3.5, 9), QPointF(14.5, 9))


def _fit_box(p):
    for x, y, a, b in ((2.5, 2.5, 1, 1), (15.5, 2.5, -1, 1), (2.5, 15.5, 1, -1), (15.5, 15.5, -1, -1)):
        p.drawLine(QPointF(x, y), QPointF(x + 3.5 * a, y))
        p.drawLine(QPointF(x, y), QPointF(x, y + 3.5 * b))
    p.drawRect(QRectF(6, 6, 6, 6))


def _floor(p):
    for a, b in (((1.5, 14.5), (5.5, 4.5)), ((16.5, 14.5), (12.5, 4.5)), ((9, 14.5), (9, 4.5)), ((1.5, 14.5), (16.5, 14.5)),
                 ((3.7, 9), (14.3, 9)), ((5.5, 4.5), (12.5, 4.5))):
        p.drawLine(QPointF(*a), QPointF(*b))


def _spin(p):
    p.drawLine(QPointF(9, 1.5), QPointF(9, 6))
    p.drawLine(QPointF(9, 13.5), QPointF(9, 16.5))
    p.drawArc(QRectF(2, 6, 14, 7), 130 * 16, 290 * 16)
    p.setBrush(p.pen().color())
    p.drawPolygon(_poly((4.0, 4.2), (8.0, 5.9), (4.6, 8.4)))


def _letter(p, ch):
    f = p.font()
    f.setPixelSize(14)
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(0, 0, 18, 18), Qt.AlignCenter, ch)


def _cc(p):   # 자막: 둥근 상자 안의 「CC」
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(1.5, 3.5, 15, 11), 2, 2)
    for x in (4.2, 9.8):
        p.drawArc(QRectF(x, 6.6, 4, 4.8), 50 * 16, 260 * 16)


def _info(p):
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(2, 3, 14, 12), 1, 1)
    p.drawLine(QPointF(11, 3), QPointF(11, 15))


def _chevron_down(p):  # 목록 칸의 펼침 표시(∨)
    p.setBrush(Qt.NoBrush)
    p.drawPolyline(_poly((5, 7.5), (9, 11.5), (13, 7.5)))


def _sort(p):  # 정렬 아이콘(↕): 위·아래 화살표 두 개
    p.setBrush(Qt.NoBrush)
    p.drawLine(QPointF(6, 3), QPointF(6, 15))
    p.drawPolyline(_poly((3.5, 5.5), (6, 3), (8.5, 5.5)))
    p.drawLine(QPointF(12, 3), QPointF(12, 15))
    p.drawPolyline(_poly((9.5, 12.5), (12, 15), (14.5, 12.5)))


_DRAW = {
    "cc": _cc,
    "model": _cube, "m3d_plus": _plus, "m3d_minus": _minus, "m3d_fit": _fit_box, "m3d_grid": _floor, "m3d_spin": _spin,
    "m3d_help": lambda p: _letter(p, "?"), "m3d_info": _info,
    "trash": _trash, "camera": _camera, "copy": _copy, "compact": _compact, "compact_exit": _compact_exit,
    "undo": _undo, "redo": _redo, "pen": _pen, "marker": _marker, "highlighter": _highlighter, "eraser": _eraser,
    "chevron_down": _chevron_down, "sort": _sort,
    "refresh": _refresh, "home": _home, "computer": _computer, "eye": _eye, "eye_off": _eye_off,
    "play": _play, "pause": _pause, "step_fwd": _step_fwd, "step_back": _step_back, "first": _first,
    "last": _last, "loop_none": _loop, "loop_one": lambda p: _loop(p, "1"),
    "loop_all": lambda p: _loop(p, "A"), "loop_pingpong": _pingpong, "autonext": _in_order, "volume": _volume, "mute": _mute,
    "vm_list": _vm_list, "vm_small": _vm_small, "vm_large": _vm_large, "star": _star, "folder": _folder, "drive": _drive, "cloud": _cloud,
    "fullscreen": _fullscreen, "panel": _panel, "browser": _browser, "swap": _swap, "link": _link, "color": _color,
    "single": _l_single, "side": _l_side, "stack": _l_stack, "quad": _l_quad, "wipe": _l_wipe,
    "diff": _l_diff, "overlay": _l_overlay,
}
_FILLED = {"play", "pause", "step_fwd", "step_back", "first", "last"}
_cache: dict[str, QIcon] = {}


def _pixmap(name: str, color: str, size: int) -> QPixmap:
    s = 2
    pm = QPixmap(size * s, size * s)
    pm.setDevicePixelRatio(s)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / N, size / N)
    pen = QPen(QColor(color), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QColor(color) if name in _FILLED else Qt.NoBrush)
    _DRAW[name](p)
    p.end()
    return pm


def icon(name: str, size: int = 18, accent: bool = False) -> QIcon:
    """accent: 체크할 수 없는 단추(메뉴 단추)를 켜진 색으로"""
    key = f"{name}:{size}:{accent}"
    if key not in _cache:
        ic = QIcon()
        ic.addPixmap(_pixmap(name, theme.ACCENT if accent else theme.FG, size), QIcon.Normal, QIcon.Off)
        ic.addPixmap(_pixmap(name, theme.ACCENT, size), QIcon.Normal, QIcon.On)
        ic.addPixmap(_pixmap(name, theme.FG_OFF, size), QIcon.Disabled, QIcon.Off)
        ic.addPixmap(_pixmap(name, theme.FG_OFF, size), QIcon.Disabled, QIcon.On)
        _cache[key] = ic
    return _cache[key]


def hidden_icon(size: int = 18) -> QIcon:
    """「숨김 보기」 단추: 꺼짐 = 사선 그은 눈(회색), 켜짐 = 뜬 눈(강조색)"""
    key = f"hidden_toggle:{size}"
    if key not in _cache:
        ic = QIcon()
        ic.addPixmap(_pixmap("eye_off", theme.FG_DIM, size), QIcon.Normal, QIcon.Off)
        ic.addPixmap(_pixmap("eye", theme.ACCENT, size), QIcon.Normal, QIcon.On)
        _cache[key] = ic
    return _cache[key]
