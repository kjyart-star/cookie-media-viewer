"""슬롯들의 동기 제어. 공통 시계 t(초)를 두고 슬롯 i 는 t + offset[i]/fps[i] 위치를 보여 준다."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QElapsedTimer, QObject, QTimer, Signal

from .media import Sequence

TICK_MS = 100
REV_MS = 16  # 역재생 시 시퀀스를 직접 탐색하는 주기
# 긴 영상을 빠르게 훑을 때만 키프레임 탐색(정확 탐색은 키프레임부터 디코드해 와야 해서 그림 수가 적다). 그림이 끄는 방향의 반대로
# 튀지 않게: 키프레임은 목표보다 앞이므로, 앞으로 갈 때는 마지막 정확 위치에서 키프레임 간격보다 넉넉히 벗어난 뒤에만 쓴다.
SCRUB_LONG = 60.0       # 이보다 긴 영상만
SCRUB_FAR = 1.0         # 마우스 이동 한 번에 이만큼(초) 넘게 뛰면 빠른 훑기
SCRUB_SAFE = 12.0       # 앞으로: 마지막 정확 위치에서 이만큼(초) 벗어난 뒤
SCRUB_SETTLE_MS = 100   # 마우스가 이만큼 멈추면 정확 탐색


def pingpong_turn(t: float, direction: int, lo: float, hi: float, eps: float = 0.0) -> int:
    """핑퐁(앞뒤 반복) 방향 결정: 정방향(+1)에서 hi(끝 또는 구간 B)에 닿으면 -1, 역방향(-1)에서 lo(처음 또는 구간 A)에 닿으면 +1,
    아니면 지금 방향 그대로. eps 는 한 프레임의 절반 같은 허용 오차."""
    if direction > 0 and t >= hi - eps:
        return -1
    if direction < 0 and t <= lo + eps:
        return 1
    return 1 if direction >= 0 else -1


class SyncController(QObject):
    changed = Signal()  # 재생 상태·위치 갱신(tick 마다)
    ended = Signal()    # 반복 없이 끝까지 재생되어 멈춘 순간

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self.offsets = [0, 0, 0, 0]
        self.loop = False
        self.pingpong = False   # 끝에 닿으면 방향을 뒤집어 처음까지, 처음에 닿으면 다시 정방향(A-B 구간이면 그 안에서)
        self.ab: tuple[float | None, float | None] = (None, None)
        self._playing = False
        self._linked = True
        self._speed = 1.0
        self._scrub_t: float | None = None   # 타임라인을 끄는 중이면 마우스가 가리키는 시각
        self._landing: tuple[float, float] | None = None   # 놓은 직후: (놓은 시각, 포기 시각). 화면이 닿을 때까지 그 번호를 보인다
        self._coarse = False                 # 끄는 중 키프레임으로 훑는 중
        self._anchor = 0.0                   # 끄는 중 마지막으로 정확 탐색한 시각
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SCRUB_SETTLE_MS)
        self._settle.timeout.connect(self._scrub_settle)
        self._audio_slot = 0
        self._volume = 100
        self._muted = False
        self._dir = 1
        self._rev_t0 = 0.0
        self._rev_clock = QElapsedTimer()
        self._rev_last: dict[int, int] = {}
        self._rev_timer = QTimer(self)
        self._rev_timer.setInterval(REV_MS)
        self._rev_timer.timeout.connect(self._rev_step)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._timer.start()

    # ---- 내부 ----
    def _players(self):
        return [(i, p) for i, p in enumerate(self.canvas.players()) if p is not None and p.source is not None]

    @staticmethod
    def _moving(ps):
        """정지 이미지 칸을 뺀 목록. 움직이는 칸이 하나도 없으면(이미지끼리) 그대로."""
        mv = [(i, p) for i, p in ps if not getattr(p, "is_still", False)]
        return mv or ps

    def _ctl(self):
        """재생·탐색·프레임 이동이 닿는 슬롯들: 묶음이면 움직이는 칸 전부(정지 이미지는 끝나지 않아 뺀다), 풀면 선택 슬롯만"""
        ps = self._players()
        if self._linked:
            return self._moving(ps)
        a = self.canvas.active_slot
        one = [(i, p) for i, p in ps if i == a]
        return one or ps[:1]

    def _ref_pair(self):
        """시간·프레임 표시의 기준 슬롯: 묶음이면 움직이는 첫 슬롯, 풀면 선택 슬롯"""
        ps = self._ctl()
        return ps[0] if ps else None

    @property
    def linked(self) -> bool:
        return self._linked

    def set_linked(self, on: bool):
        """재생 묶기. 풀면 재생·탐색·프레임 이동이 선택 슬롯에만 간다.
        다시 묶을 때는 모두 멈추고, 그 순간 슬롯 사이의 위치 차이를 슬롯 오프셋으로 남긴다(기준 슬롯 = 첫 슬롯)."""
        on = bool(on)
        if on == self._linked:
            return
        if on:
            ps = self._players()
            self.pause_all()
            self._linked = True
            if ps:
                i0, p0 = self._moving(ps)[0]
                t = max(0.0, p0.time_pos - self.offsets[i0] / p0.fps)
                for i, p in ps:
                    if i != i0:
                        self.offsets[i] = round((p.time_pos - t) * p.fps)
        else:
            self._linked = False
        self.changed.emit()

    def pause_all(self):
        for _, p in self._players():
            p.pause()
        self._set_direction(1)
        self._playing = False

    def swap_slots(self, i: int, j: int):
        """슬롯 i·j 의 내용이 맞바뀌었을 때(canvas.swap_slots 뒤) 오프셋·소리 슬롯을 같이 바꾼다."""
        self.offsets[i], self.offsets[j] = self.offsets[j], self.offsets[i]
        if self._audio_slot == i:
            self._audio_slot = j
        elif self._audio_slot == j:
            self._audio_slot = i
        self._rev_last.clear()
        self._apply_audio()
        self.changed.emit()

    def _target(self, i: int, p, t: float) -> float:
        return max(0.0, t + self.offsets[i] / p.fps)

    # ---- 상태 ----
    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def time(self) -> float:
        """공통 시계(초). 기준은 첫 번째로 불러온 슬롯."""
        r = self._ref_pair()
        if r is None:
            return 0.0
        i, p = r
        return max(0.0, p.time_pos - self.offsets[i] / p.fps)

    @property
    def duration(self) -> float:
        ps = self._ctl()
        return max((p.duration for _, p in ps), default=0.0)

    @property
    def fps(self) -> float:
        r = self._ref_pair()
        return r[1].fps if r else 24.0

    @property
    def frame(self) -> int:
        """기준 슬롯의 현재 프레임(0 기준). 타임라인을 끄는 동안은 화면이 따라오기 전이라도 가리킨 프레임"""
        r = self._ref_pair()
        if r is None:
            return 0
        i, p = r
        t = self._scrub_t
        if t is None:
            if self._landing is None:
                return p.frame
            t, until = self._landing
        want = min(p.frame_count - 1, int(round(self._target(i, p, t) * p.fps)))
        ahead = p.frame - want
        if self._scrub_t is None and (ahead == 0 or (self._playing and 0 < ahead <= 3) or time.monotonic() > until):
            self._landing = None     # 화면이 놓은 곳에 닿았다
            return p.frame
        return want

    @property
    def target_frame(self) -> int:
        """기준 슬롯이 가고 있는 프레임(화면이 따라오기 전이라도)"""
        r = self._ref_pair()
        return r[1].target_frame if r else 0

    @property
    def measured_fps(self) -> float | None:
        """기준 슬롯이 실제로 따라가는 재생 속도(프레임/초, 최근 1초). 정지 0.0, 표본 부족 None."""
        r = self._ref_pair()
        return r[1].measured_fps if r else None

    @property
    def dropped_frames(self) -> int:
        """기준 슬롯의 드롭 프레임 수(이번 파일)"""
        r = self._ref_pair()
        return r[1].dropped_frames if r else 0

    @property
    def frame_count(self) -> int:
        ps = self._ctl()
        return max((p.frame_count for _, p in ps), default=0)

    @property
    def speed(self) -> float:
        return self._speed

    @property
    def direction(self) -> int:
        """+1 정방향, -1 역방향(재생 중일 때 의미 있음)"""
        return self._dir

    @property
    def volume(self) -> int:
        return self._volume

    @property
    def muted(self) -> bool:
        return self._muted

    @property
    def audio_slot(self) -> int:
        return self._audio_slot

    # ---- 제어 ----
    def play(self):
        ps = self._ctl()
        if not ps:
            return
        self._set_direction(1)
        if all(p.eof for _, p in ps):
            self.seek_time(0.0)
        self._align(self.time, soft=True)
        for _, p in ps:
            p.play()
        self._playing = True
        self.changed.emit()

    def play_reverse(self):
        """역재생. 영상은 mpv play-direction, 시퀀스는 공통 시계로 직접 탐색(프레임 정확)."""
        ps = self._ctl()
        if not ps:
            return
        if self.time <= 0.5 / self.fps:
            self.seek_time(max(0.0, self.duration - 1.0 / self.fps))
        self._set_direction(-1)
        self._align(self.time, soft=True)
        for _, p in ps:
            p.pause() if isinstance(p.source, Sequence) else p.play()
        self._rev_start(self.time)
        self._playing = True
        self.changed.emit()

    def start(self):
        """방금 연 미디어를 처음부터 재생(열기 자동 재생). play() 와 달리 이전 시각에 맞추려 탐색하지 않는다."""
        ps = self._ctl()
        if not ps:
            return
        self._set_direction(1)
        for _, p in ps:
            p.play()
        self._playing = True
        self.changed.emit()

    def pause(self):
        for _, p in self._ctl():
            p.pause()
        self._set_direction(1)
        self._playing = False
        self.changed.emit()

    def toggle(self):
        if not self._linked:  # 선택 슬롯 하나의 실제 재생 상태로 판단
            ps = self._ctl()
            self._playing = bool(ps) and not ps[0][1].paused
        self.pause() if self._playing else self.play()

    def _set_direction(self, d: int):
        self._dir = d
        if d > 0:
            self._rev_timer.stop()
        for _, p in self._ctl():
            p.set_direction(d)

    def _rev_start(self, t: float):
        self._rev_t0 = t
        self._rev_last.clear()
        self._rev_clock.start()
        self._rev_timer.start()

    def _rev_step(self):
        """역재생 중 시퀀스 슬롯을 공통 시계에 맞춰 이동하고 구간 끝을 처리한다."""
        if not self._playing or self._dir > 0:
            return
        ps = self._ctl()
        if not ps:
            return
        has_seq = any(isinstance(p.source, Sequence) for _, p in ps)
        # 시퀀스가 하나라도 있으면 시계는 직접 계산, 아니면 기준 슬롯의 mpv 위치를 쓴다
        t = max(0.0, self._rev_t0 - self._rev_clock.elapsed() / 1000.0 * self._speed) if has_seq else self.time
        a, b = self.ab
        lo = a if (a is not None and b is not None and b > a) else 0.0
        if t <= lo + 0.5 / self.fps:
            if self.pingpong:
                self._pp_flip(1, lo)
                return
            if a is not None and b is not None and b > a:
                t = b
            elif self.loop:
                t = max(0.0, self.duration - 1.0 / self.fps)
            else:
                self._stop_at(0.0)
                return
            self._align(t)
            self._rev_start(t)
            return
        if has_seq:
            for i, p in ps:
                if isinstance(p.source, Sequence):
                    n = int(self._target(i, p, t) * p.fps + 1e-6)
                    if self._rev_last.get(i) != n:
                        self._rev_last[i] = n
                        p.seek(n / p.fps)

    def _pp_flip(self, direction: int, t: float):
        """핑퐁: 끝(또는 B)에서 역방향으로, 처음(또는 A)에서 정방향으로 뒤집어 계속 재생한다.
        시퀀스 역방향은 _rev_step 이 직접 탐색, 영상은 mpv play-direction(끝에서 뒤집을 땐 마지막 프레임으로 먼저 이동)."""
        self._playing = True
        if direction < 0:
            self._set_direction(-1)
            self._align(t)
            for _, p in self._ctl():
                p.pause() if isinstance(p.source, Sequence) else p.play()
            self._rev_start(t)
        else:
            self._set_direction(1)
            self._align(t)
            for _, p in self._ctl():
                p.play()
        self.changed.emit()

    def _stop_at(self, t: float):
        self.pause()
        self.seek_time(t)
        self.ended.emit()

    def jkl(self, direction: int):
        """L/J: 같은 방향으로 재생 중이면 배속을 1→2→4→8 로 올리고, 아니면 그 방향으로 1배속 재생."""
        if self._playing and self._dir == direction:
            nxt = {1.0: 2.0, 2.0: 4.0, 4.0: 8.0}.get(self._speed, 1.0)
            self.set_speed(nxt)
            if direction < 0:
                self._rev_start(self.time)
            return
        self.set_speed(1.0)
        self.play() if direction > 0 else self.play_reverse()

    def _align(self, t: float, soft: bool = False):
        """모든 슬롯을 t 에 맞춘다. soft 면 이미 반 프레임 안에 있는 슬롯은 건드리지 않는다
        (정확 탐색은 libmpv 에서 200ms 이상 걸려서, 재생 시작마다 걸면 첫 0.2초를 잃는다)."""
        self._landing = None
        for i, p in self._ctl():
            tgt = self._target(i, p, t)
            if soft and abs(p.time_pos - tgt) <= 0.5 / p.fps:
                continue
            p.seek(tgt)

    def seek_time(self, t: float):
        self._align(max(0.0, t))
        self.changed.emit()

    def seek_frame(self, n: int):
        self.seek_time(max(0.0, n - 0.25) / self.fps)  # mpv 는 프레임 사이 시각이면 다음 프레임을 보여 준다

    def step(self, delta: int):
        """프레임 단위 이동(정지 상태로 만든다). 시퀀스는 목표 프레임으로 탐색, 영상은 ±1 이면 mpv 프레임 스텝, 그 이상은 탐색."""
        if self._playing:
            self.pause()
        self._landing = None
        ps = self._ctl()
        if abs(delta) == 1 or all(isinstance(p.source, Sequence) for _, p in ps):
            # 움직일 여유가 있는 칸이 하나라도 있는 만큼만 옮긴다. 짧은 칸은 끝에 머물되 목표는 같이 가서 어긋나지 않는다
            room = max((p.frame_count - 1 - p.step_pos if delta > 0 else p.step_pos for _, p in ps), default=0)
            d = max(0, min(abs(delta), room)) * (1 if delta > 0 else -1)
            for _, p in ps:
                if not isinstance(p.source, Sequence):
                    p.step(delta)
                elif d:
                    p.goto(p.step_pos + d)
        else:
            self.seek_time(self.time + delta / self.fps)
        self.changed.emit()

    # ---- 타임라인 스크럽: 끄는 동안에도 정확 탐색 ----
    # 키프레임 탐색은 GOP 가 긴 영상에서 그림이 안 바뀐다. 밀린 절대 탐색은 libmpv 가 마지막 것만 남기고, 앞 탐색의 그림이
    # 나올 때까지(최대 0.3초) 기다려 주므로 여기서 따로 조절하지 않는다(mpv player/playloop.c execute_queued_seek).
    def scrub_begin(self):
        """스크럽 시작. 재생 중이었으면 멈추고, scrub_end 에서 되돌린다."""
        self._scrub_was_playing = self._playing
        self._scrub_t = None
        self._coarse = False
        if self._playing:
            self.pause()

    def scrub_to(self, t: float):
        """끄는 중 위치(초). 보통은 그 프레임으로, 긴 영상을 빠르게 훑는 동안은 앞선 키프레임으로 이동."""
        t = max(0.0, t)
        prev = self._scrub_t
        if t == prev:      # 같은 프레임 칸 안에서 움직임 — 다시 탐색하지 않는다
            return
        self._scrub_t = t
        far = prev is not None and self.duration > SCRUB_LONG and abs(t - prev) > SCRUB_FAR
        # 키프레임 그림에서 뒤로는 계속 키프레임(정확 탐색은 그림이 앞으로 튄다)
        self._coarse = self._coarse and (t < prev or far) or far and (t < prev or t - self._anchor >= SCRUB_SAFE)
        if far or self._coarse:
            self._settle.start()
        else:
            self._settle.stop()
            self._anchor = t
        # 앞으로 빠르게 가기 시작한 처음 몇 번은 보내지 않는다(그림은 _anchor 에 머문다). 그래야 첫 키프레임이 그 뒤에 온다
        if self._coarse or not far:
            self._scrub_seek(t, self._coarse)
        self.changed.emit()

    def _scrub_settle(self):
        """빠르게 훑다가 마우스가 멈췄다: 가리킨 프레임을 정확히"""
        if self._scrub_t is None:
            return
        self._coarse, self._anchor = False, self._scrub_t
        self._scrub_seek(self._scrub_t, False)

    def _scrub_seek(self, t: float, coarse: bool):
        """시퀀스는 모든 프레임이 키프레임이라 늘 빠른 탐색으로 충분."""
        for i, p in self._ctl():
            tgt = self._target(i, p, t)
            if isinstance(p.source, Sequence):
                # mpv 의 키프레임 탐색은 프레임 사이 시각을 내림한다(정확 탐색은 올림). 그대로 넘기면 끄는 동안 한 칸 앞
                # 프레임이 보이고 놓는 순간 튄다(깜박임) -> 같은 프레임의 안쪽 시각으로 겨냥
                p.seek_fast((math.ceil(tgt * p.fps - 1e-6) + 0.25) / p.fps)
            else:
                (p.seek_fast if coarse else p.seek)(tgt)

    def scrub_end(self, t: float | None = None):
        """놓았을 때 정확 탐색 한 번. t 없으면 마지막 scrub_to 위치. 끌기 전에 재생 중이었으면 다시 재생."""
        t = self._scrub_t if t is None else t
        self._settle.stop()
        if t is not None:
            self.seek_time(t)
            self._landing = (t, time.monotonic() + 1.0)
        self._scrub_t = None
        if getattr(self, "_scrub_was_playing", False):
            self._scrub_was_playing = False
            self.start()   # 위에서 이미 맞췄다. play() 는 아직 갱신 전인 옛 위치·끝 표시를 보고 되돌려 놓을 수 있다

    def seek_relative(self, seconds: float):
        self.seek_time(self.time + seconds)

    def set_speed(self, v: float):
        self._speed = max(0.1, min(8.0, float(v)))
        for _, p in self._players():
            p.speed = self._speed
        if self._dir < 0 and self._playing:
            self._rev_start(self.time)

    def set_offset(self, slot: int, frames: int):
        """슬롯의 프레임 오프셋을 바꾸고 즉시 다시 맞춘다."""
        t = self.time
        self.offsets[slot] = int(frames)
        self._align(t)

    def nudge_offset(self, slot: int, delta: int):
        self.set_offset(slot, self.offsets[slot] + delta)

    def fps_changed(self):
        """시퀀스 fps 를 바꿨다(Player.reload_fps 뒤): 역재생 시계를 지금 위치에서 다시 시작"""
        self._rev_last.clear()
        if self._dir < 0 and self._playing:
            self._rev_start(self.time)
        self.changed.emit()

    def set_loop(self, on: bool):
        self.loop = bool(on)

    def set_pingpong(self, on: bool):
        self.pingpong = bool(on)

    def set_ab(self, a: float | None, b: float | None):
        self.ab = (a, b)

    def clear_ab(self):
        self.ab = (None, None)

    def set_audio_slot(self, slot: int):
        """소리는 선택한 슬롯 하나만."""
        self._audio_slot = slot
        self._apply_audio()

    def set_volume(self, v: int):
        self._volume = max(0, min(100, int(v)))
        self._apply_audio()

    def set_muted(self, on: bool):
        self._muted = bool(on)
        self._apply_audio()

    def _apply_audio(self):
        for i, p in enumerate(self.canvas.players()):
            if p is not None:
                p.set_volume(self._volume)
                p.set_mute(self._muted or i != self._audio_slot)

    def apply_new_player(self, slot: int):
        """새로 불러온 슬롯에 현재 배속·음소거 설정과 위치를 적용."""
        p = self.canvas.players()[slot]
        if p is None:
            return
        self._landing = None
        p.speed = self._speed
        p.set_loop(False)
        self._apply_audio()

    # ---- 주기 처리: 드리프트 보정·반복 ----
    def tick(self):
        ps = self._ctl()
        if ps and self._playing and self._dir < 0:
            pass  # 역재생은 _rev_step 이 처리
        elif ps and self._playing:
            if all(p.eof or getattr(p, "failed", False) for _, p in ps):
                if all(getattr(p, "failed", False) for _, p in ps):   # 열리지 않은 파일: 되풀이하지 않고 끝난 것으로
                    self._playing = False
                    self.ended.emit()
                elif self.pingpong:
                    self._pp_flip(-1, max(0.0, self.duration - 1.0 / self.fps))
                elif self.loop:
                    self.seek_time(self.ab[0] or 0.0)
                    for _, p in ps:
                        p.play()
                else:
                    self._playing = False
                    self.ended.emit()
            else:
                t = self.time
                a, b = self.ab
                if a is not None and b is not None and b > a and t >= b:
                    if self.pingpong:
                        self._pp_flip(-1, b)
                    else:
                        self.seek_time(a)
                else:
                    (i0, _), rest = ps[0], ps[1:]
                    for i, p in rest:
                        if p.eof or p.source is None:
                            continue
                        if abs(p.time_pos - self._target(i, p, t)) > max(2.5 / p.fps, 0.08):
                            p.seek(self._target(i, p, t))
        self.changed.emit()
