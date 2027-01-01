"""캔버스 위에 얹는 투명 표시층: 슬롯 라벨(파일명·해상도·오프셋), 선택 테두리, 빈 슬롯 안내, 드롭 대상 강조.
화면 표시(OSD): 음량·탐색·배속·재생/정지를 바꾸면 아이콘 + 막대 + 숫자를 OSD_MS 동안 보인다(전체 화면에서도 보임).
음량·음소거·탐색은 오른쪽 위에 작게, 재생/정지는 화면 한가운데, 그 밖은 아래 재생 단추 위.
마우스는 통과시키고 캔버스 캡처(스크린샷)에는 들어가지 않는다."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .. import subtitles
from ..media import Sequence
from . import actions as AC
from .actions import KM
from . import coverart, theme, waveform
from .entries import seq_label
from .icons import icon
from .i18n import tr

OSD_MS = 1500   # 화면 표시(OSD)를 보이는 시간
CORNER_KINDS = ("volume", "mute", "seek_f", "seek_b")    # 오른쪽 위에 작게 띄우는 것
CENTER_KINDS = ("play", "pause")     # 화면 한가운데(그 밖은 재생 단추 위)
CORNER_SCALE = 0.8
CORNER_MARGIN = 12.0


class SlotOverlay(QWidget):
    def __init__(self, canvas, sync, parent=None):
        super().__init__(parent)
        self.canvas, self.sync = canvas, sync
        self.show_labels = True
        self.show_frames = True   # 비교 중 슬롯 라벨에 그 슬롯의 현재 프레임
        self.osd = True           # 화면 표시(OSD) 켜짐(기본 켜짐)
        self.osd_event: dict | None = None   # {"kind", "text", "frac"(0~1|None), "sub"} — 표시 중인 것
        self.fullscreen = False   # 전체 화면: 영상 외의 표시(슬롯 라벨·테두리·안내)를 모두 숨긴다
        self._osd_timer = QTimer(self)
        self._osd_timer.setSingleShot(True)
        self._osd_timer.timeout.connect(self._osd_hide)
        self.drop_slot: int | None = None
        self.cache_badge = lambda slot: ""   # 슬롯 -> 「캐시 1/2」 같은 표시(없으면 빈 글). 메인 창이 연결
        self.osd_anchor = lambda: (None, None)   # (OSD 가운데 x, 아래 한계 y — 떠 있는 조작 막대 윗변). 메인 창이 연결
        self.osd_rect = QRectF()                 # 마지막으로 그린 OSD 자리(점검용)
        self.pills: list[tuple[int, QRectF]] = []  # 마지막으로 그린 슬롯 라벨(풍선용)
        self._new: list[tuple[int, QRectF]] = []
        self.waves = coverart.AudioStore(self)
        self.waves.ready.connect(self.update)
        canvas.wipeChanged.connect(self.update)   # 분할선을 끌 때 캔버스와 같은 순간에 라벨·테두리도 옮긴다(주기 갱신을 기다리지 않음)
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

    # ---- 화면 표시(OSD) ----
    def show_osd(self, kind: str, text: str, frac: float | None = None, sub: str = "", level: float = 1.0,
                 force: bool = False, ms: int = OSD_MS):
        """kind: volume mute seek_f seek_b speed play pause, 또는 끝에서 할 동작의 아이콘 이름(loop_* autonext). frac 는 막대(0~1), sub 는 작은 둘째 줄, level 은 스피커 파동 수."""
        if not self.osd and not force:     # force: 「간략히 보기」의 나가는 길 안내는 OSD 를 꺼도 한 번
            return
        self.osd_event = {"kind": kind, "text": text, "frac": frac, "sub": sub, "level": level, "force": force}
        self._osd_timer.start(ms)
        self.update()

    def _osd_hide(self):
        self.osd_event = None
        self.update()

    def hide_osd(self):
        self._osd_timer.stop()
        self.osd_event = None
        self.update()

    @staticmethod
    def _osd_icon(p: QPainter, kind: str, r: QRectF, level: float, color=None):
        """r 안에 단순 아이콘(벡터, 기본 흰색)"""
        x, y, w, h = r.x(), r.y(), r.width(), r.height()
        col = QColor(color or "#ffffff")
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        pt = lambda a, b: QPointF(x + a * w, y + b * h)  # noqa: E731
        if kind in ("volume", "mute"):
            p.drawPolygon(QPolygonF([pt(0.08, 0.38), pt(0.28, 0.38), pt(0.52, 0.16), pt(0.52, 0.84), pt(0.28, 0.62), pt(0.08, 0.62)]))
            p.setBrush(Qt.NoBrush)
            pen = QPen(col, max(2.0, w * 0.07), Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            if kind == "mute":
                p.drawLine(pt(0.66, 0.38), pt(0.92, 0.62))
                p.drawLine(pt(0.92, 0.38), pt(0.66, 0.62))
            else:
                n = 0 if level <= 0 else (1 if level < 0.34 else 2 if level < 0.67 else 3)
                for k in range(n):
                    rr = 0.14 + 0.13 * k
                    p.drawArc(QRectF(x + (0.52 - rr * 0.5) * w, y + (0.5 - rr) * h, rr * w * 1.3, rr * 2 * h), -45 * 16, 90 * 16)
        elif kind == "play":
            p.drawPolygon(QPolygonF([pt(0.22, 0.14), pt(0.84, 0.5), pt(0.22, 0.86)]))
        elif kind == "pause":
            p.drawRoundedRect(QRectF(x + 0.2 * w, y + 0.14 * h, 0.2 * w, 0.72 * h), 2, 2)
            p.drawRoundedRect(QRectF(x + 0.6 * w, y + 0.14 * h, 0.2 * w, 0.72 * h), 2, 2)
        elif kind == "seek_f":
            p.drawPolygon(QPolygonF([pt(0.06, 0.2), pt(0.5, 0.5), pt(0.06, 0.8)]))
            p.drawPolygon(QPolygonF([pt(0.5, 0.2), pt(0.94, 0.5), pt(0.5, 0.8)]))
        elif kind == "seek_b":
            p.drawPolygon(QPolygonF([pt(0.94, 0.2), pt(0.5, 0.5), pt(0.94, 0.8)]))
            p.drawPolygon(QPolygonF([pt(0.5, 0.2), pt(0.06, 0.5), pt(0.5, 0.8)]))
        elif kind.startswith("loop_") or kind in ("autonext", "camera", "copy"):   # 조작 막대 단추와 같은 그림
            p.drawPixmap(r.topLeft(), icon(kind, int(w)).pixmap(int(w), int(h)))
        elif kind in ("cc", "compact_exit"):
            p.drawPixmap(r.topLeft(), icon(kind, int(w)).pixmap(int(w), int(h)))
        else:   # speed: 계기판
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(col, max(2.0, w * 0.08), Qt.SolidLine, Qt.RoundCap))
            p.drawArc(QRectF(x + 0.08 * w, y + 0.18 * h, 0.84 * w, 0.84 * h), 0, 180 * 16)
            p.drawLine(pt(0.5, 0.6), pt(0.75, 0.32))

    def _osd_place(self, w: float, h: float) -> QRectF:
        """화면 아래, 재생 단추 바로 위. 채널 보기 안내와 떠 있는 조작 막대(전체 화면)가 있으면 그 위."""
        cx, limit = self.osd_anchor()
        room = self.width() - getattr(self, "right_inset", 0)     # 「자막 설정」 패널이 가린 오른쪽은 빼고
        cx = room / 2 if cx is None else min(cx, room / 2) if room < self.width() else cx
        bottom = self.height() - 12.0
        if limit is not None:
            bottom = min(bottom, limit - 8.0)
        if self.channel_text():
            bottom = min(bottom, self._channel_top() - 8.0)
        x = max(4.0, min(cx - w / 2, room - w - 4.0)) if w <= self.width() - 8 else (self.width() - w) / 2
        for top, end in self._subtitle_zones():
            if bottom > top and bottom - h < end and top - 8.0 - h >= 4.0:
                bottom = top - 8.0
        return QRectF(x, max(4.0, bottom - h), w, h)

    def _safe_top(self) -> float:
        """노치·제목 줄이 오버레이 윗부분을 가리는 높이"""
        h = self.window().windowHandle()
        if h is None or not hasattr(h, "safeAreaMargins"):
            return 0.0
        return max(0.0, h.safeAreaMargins().top() - self.mapTo(self.window(), QPoint(0, 0)).y())

    def _top_subtitle_zones(self) -> list[tuple[float, float]]:
        """화면 위에 놓이는 보조 자막(두 줄)의 세로 구간"""
        cv, d, out = self.canvas, self.canvas.devicePixelRatioF(), []
        for i, (_x, y, _w, h) in cv.source_rects().items():
            p = cv.player(i)
            if p is None or not p.sub_shown or not any(t["secondary"] for t in p.tracks("sub")):
                continue
            top = y + h * subtitles.PREFS["sec_pos"] / 100
            out.append((top / d, (top + h * 2 * 1.3 * subtitles.PREFS["size"] * subtitles.PREFS["scale"] / 720) / d))
        return out

    def _osd_corner(self, w: float, h: float) -> QRectF:
        """오른쪽 위. 이름표·캐시 표시·자막과 겹치면 그 아래로."""
        room = self.width() - getattr(self, "right_inset", 0)
        x = max(4.0, room - w - CORNER_MARGIN)
        y = CORNER_MARGIN + self._safe_top()
        blocks = [r for _s, r in self._new]
        blocks += [QRectF(0, a, self.width(), b - a) for a, b in self._subtitle_zones() + self._top_subtitle_zones()]
        while True:
            hit = [b for b in blocks if b.intersects(QRectF(x, y, w, h))]
            if not hit:
                break
            y = max(b.bottom() for b in hit) + 8.0
        return QRectF(x, max(4.0, min(y, self.height() - h - 4.0)), w, h)

    def _osd_center(self, w: float, h: float) -> QRectF:
        """화면 한가운데. 여러 개를 나란히 볼 때도 모두 함께 재생·정지하므로 화면 전체의 가운데"""
        room = self.width() - getattr(self, "right_inset", 0)
        return QRectF((room - w) / 2, (self.height() - h) / 2, w, h)

    def _subtitle_zones(self) -> list[tuple[float, float]]:
        """자막이 켜진 영상마다 자막이 놓이는 세로 구간(위젯 좌표). 두 줄까지를 자리로 본다(subtitles.mpv_options 의 720 기준 값)."""
        cv, d, out = self.canvas, self.canvas.devicePixelRatioF(), []
        for i, (_x, y, _w, h) in cv.source_rects().items():
            p = cv.player(i)
            if p is None or not p.sub_shown:
                continue
            pos = subtitles.view_props(any(t["secondary"] for t in p.tracks("sub")))["sub-pos"] - p.sub_lift
            end = y + h * pos / 100
            out.append(((end - h * (30 + 2 * subtitles.PREFS["size"] * 1.15 * subtitles.PREFS["scale"]) / 720) / d, end / d))
        return sorted(out, key=lambda z: -z[0])

    def _paint_osd(self, p: QPainter):
        ev = self.osd_event
        if not ev or not (self.osd or ev.get("force")):
            return
        corner = ev["kind"] in CORNER_KINDS
        k = CORNER_SCALE if corner else 1.0
        f1 = QFont(self.font())
        f1.setPixelSize(round(22 * k))
        f1.setBold(True)
        f2 = QFont(f1)
        f2.setPixelSize(11 if corner else 13)
        f2.setBold(False)
        m1, m2 = QFontMetrics(f1), QFontMetrics(f2)
        ic, bar_w, pad, gap = (round(v * k) for v in (34, 150, 18, 14))
        txt_w = m1.horizontalAdvance(ev["text"])
        if ev["frac"] is not None:
            txt_w = max(txt_w, round(44 * k))
        row = ic + (gap + bar_w if ev["frac"] is not None else 0) + (gap + txt_w if txt_w else 0)     # 첫 줄의 폭
        if ev["frac"] is not None and row + pad * 2 > self.width() - 8:   # 아주 좁은 창: 막대를 줄인다
            cut = min(bar_w - 30, row + pad * 2 - (self.width() - 8))
            bar_w, row = bar_w - cut, row - cut
        w = pad * 2 + max(row, m2.horizontalAdvance(ev["sub"]) if ev["sub"] else 0)
        h = round((74 if ev["sub"] else 60) * k)
        place = self._osd_corner if corner else self._osd_center if ev["kind"] in CENTER_KINDS else self._osd_place
        r = place(w, h)
        self.osd_rect = r
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(r, 12 * k, 12 * k)
        x = r.left() + (w - row) / 2        # 둘째 줄이 더 길면 첫 줄도 가운데로
        cy = r.top() + 60 * k / 2
        bh = 6 * k      # 막대 두께
        self._osd_icon(p, ev["kind"], QRectF(x, cy - ic / 2, ic, ic), ev.get("level", 1.0))
        x += ic + gap
        if ev["frac"] is not None:
            fr = max(0.0, min(1.0, ev["frac"]))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            p.drawRoundedRect(QRectF(x, cy - bh / 2, bar_w, bh), bh / 2, bh / 2)
            p.setBrush(QColor(theme.ACCENT))
            p.drawRoundedRect(QRectF(x, cy - bh / 2, max(bh, bar_w * fr) if fr > 0 else 0.0, bh), bh / 2, bh / 2)
            x += bar_w + gap
        p.setFont(f1)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(x, cy - m1.height() / 2, txt_w, m1.height()), Qt.AlignLeft | Qt.AlignVCenter, ev["text"])
        if ev["sub"]:
            p.setFont(f2)
            p.setPen(QColor(200, 200, 200))
            p.drawText(QRectF(r.left() + pad, r.bottom() - m2.height() - 8 * k, w - pad * 2, m2.height()), Qt.AlignHCenter | Qt.AlignVCenter, ev["sub"])
        p.restore()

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
        self._paint_audio(p)                                  # 파형은 화면 내용이라 전체 화면에서도 그린다
        p.setFont(f)
        cells = [] if self.fullscreen else cv.cell_rects()    # 전체 화면은 영상·이미지와 OSD 만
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
                self._frame(p, rect, theme.SELECT_LINE, 2)
            elif multi:
                self._frame(p, rect, theme.LINE, 1)
            if self.drop_slot == a:
                c = QColor(theme.ACCENT)
                c.setAlpha(60)
                p.fillRect(rect, c)
                self._frame(p, rect, theme.ACCENT, 3)
        self._paint_badges(p)
        self._paint_channel(p)
        self._paint_osd(p)
        p.end()
        self.pills = self._new

    # ---- 오디오(파형) ----
    def audio_cells(self) -> list[tuple[int, QRectF]]:
        """파형을 그릴 (슬롯, 영역). 와이프는 나뉜 쪽마다, 차이는 두 슬롯이 다 오디오일 때 선택 슬롯만."""
        cv = self.canvas
        out = []
        for a, b, rect in cv.cell_rects():
            if b < 0:
                out.append((a, rect))
            elif cv.layout == "diff":
                if all(cv.player(i) is None or cv.player(i).audio_only for i in (a, b)):
                    out.append((cv.active_slot if cv.active_slot in (a, b) else a, rect))
            else:
                k = cv.wipe_pos
                if cv.wipe_vertical:
                    cut = rect.width() * k
                    out += [(a, QRectF(rect.left(), rect.top(), cut, rect.height())),
                            (b, QRectF(rect.left() + cut, rect.top(), rect.width() - cut, rect.height()))]
                else:
                    cut = rect.height() * k
                    out += [(a, QRectF(rect.left(), rect.top(), rect.width(), cut)),
                            (b, QRectF(rect.left(), rect.top() + cut, rect.width(), rect.height() - cut))]
        return [(i, r) for i, r in out if cv.player(i) is not None and cv.player(i).audio_only]

    def audio_layout(self, i: int, cell: QRectF) -> dict:
        """앨범 그림이 있으면 그림과 글, 없으면 파형 배치. 그림을 확인하는 중이면 빈 배치(파형이 잠깐 보이지 않게)"""
        info = self.waves.cover(self.canvas.player(i).source)
        return {} if info is None else coverart.layout(cell, info)

    def wave_hit(self, pos):
        """위젯 좌표가 그려진 파형 위면 (슬롯, 파형 사각형)"""
        for i, cell in self.audio_cells():
            r = self.audio_layout(i, cell).get("wave")
            if r is not None and r.contains(pos) and self.waves.get(self.canvas.player(i).source) is not None:
                return i, r
        return None

    def wave_positions(self) -> tuple:
        """재생 머리의 화면 위치들(바뀌면 다시 그린다)"""
        out = []
        for i, cell in self.audio_cells():
            r, pl = self.audio_layout(i, cell).get("wave"), self.canvas.player(i)
            out.append((i, round(waveform.pos_to_x(pl.time_pos, pl.duration, r)) if r is not None else 0, round(pl.duration, 2)))
        return tuple(out)

    @staticmethod
    def audio_info(duration: float, w) -> str:
        parts = [waveform.clock(duration)] if duration > 0 else []
        if w is not None:
            if w.codec:
                parts.append(w.codec.split("_")[0].upper())
            if w.rate:
                parts.append(f"{w.rate / 1000:g} kHz")
            if w.channels:
                parts.append(tr("audio.mono") if w.channels == 1 else tr("audio.stereo") if w.channels == 2
                             else tr("audio.channels", n=w.channels))
        return "  ·  ".join(parts)

    def _paint_audio(self, p: QPainter):
        for i, cell in self.audio_cells():
            pl = self.canvas.player(i)
            info = self.waves.cover(pl.source)
            if info is None:        # 그림 확인 중
                continue
            at = coverart.layout(cell, info)
            if "art" in at:         # 그림이 있으면 파형은 만들지도 그리지도 않는다
                coverart.paint(p, at, info, self.font(), pl.title, self.audio_info(pl.duration or info.duration, info))
                continue
            wave = self.waves.get(pl.source)
            icon = at["icon"]
            p.save()
            r = at.get("wave")
            if r is None or wave is None:   # 작은 칸, 또는 파형을 아직(영영) 못 만듦: 큰 소리 아이콘
                if r is not None:
                    s = min(96.0, r.height() * 0.6)
                    icon = QRectF(r.center().x() - s / 2, r.center().y() - s / 2, s, s)
                self._osd_icon(p, "volume", icon, 1.0, theme.ACCENT)
            else:
                self._osd_icon(p, "volume", icon, 1.0, theme.FG_DIM)
                x = waveform.pos_to_x(pl.time_pos, pl.duration or wave.duration, r)
                waveform.draw_wave(p, r, wave.peaks, x)
                p.fillRect(QRectF(x - 1, r.top() - 6, 2, r.height() + 12), QColor("#f2f2f4"))
            if r is not None:
                f = QFont(self.font())
                f.setPixelSize(15)
                f.setBold(True)
                p.setFont(f)
                p.setPen(QColor(theme.FG))
                p.drawText(at["name"], Qt.AlignCenter,
                           QFontMetrics(f).elidedText(pl.title, Qt.ElideMiddle, int(at["name"].width())))
                f.setPixelSize(12)
                f.setBold(False)
                p.setFont(f)
                p.setPen(QColor(theme.FG_DIM))
                p.drawText(at["info"], Qt.AlignCenter, self.audio_info(pl.duration, wave))
            p.restore()

    def _paint_badges(self, p: QPainter):
        """캐시(줄였거나 EXR)를 보는 슬롯 칸 오른쪽 위에 「캐시 1/2」 — 화면이 원본과 같지 않다는 표시(전체 화면에서도)"""
        for a, b, rect in self.canvas.cell_rects():
            for k, slot in enumerate([a] if b < 0 else [a, b]):
                t = self.cache_badge(slot)
                if t:
                    self._pill(p, rect.right() - 8, rect.top() + 8 + 28 * k, t, True, right=True, maxw=rect.width())

    def channel_text(self) -> str:
        """채널 보기 중이면 아래 가운데에 계속 띄울 글, RGB 면 빈 글"""
        ch = self.canvas.channel
        if ch == "rgb":
            return ""
        name = AC.BY_ID[f"ch_{ch}"].name
        # 그 채널 키(없으면 순환 키 — 마지막 채널인 휘도에서는 다음이 RGB)
        key = KM.first_key(f"ch_{ch}") or (KM.first_key("ch_cycle") if ch == "luma" else "")
        return tr("overlay.channel", name=name, key=key) if key else tr("overlay.channel_nokey", name=name)

    def _channel_font(self) -> QFont:
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setBold(True)
        return f

    def _channel_top(self) -> float:
        return self.height() - QFontMetrics(self._channel_font()).height() - 16

    def _paint_channel(self, p: QPainter):
        """파일 이름 숨김·전체 화면과 상관없이 그린다(흑백으로 보이는 까닭을 알 수 있게)"""
        text = self.channel_text()
        if not text:
            return
        p.setFont(self._channel_font())
        fm = p.fontMetrics()
        w = min(fm.horizontalAdvance(text) + 14, self.width() - 16)
        self._pill(p, (self.width() - w) / 2, self._channel_top(), text, True, maxw=self.width(), slot=None)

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
                self._frame(p, r, theme.SELECT_LINE, 2)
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
