"""슬롯들의 동기 제어. 공통 시계 t(초)를 두고 슬롯 i 는 t + offset[i]/fps[i] 위치를 보여 준다."""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

TICK_MS = 100


class SyncController(QObject):
    changed = Signal()  # 재생 상태·위치 갱신(tick 마다)

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self.offsets = [0, 0, 0, 0]
        self.loop = False
        self.ab: tuple[float | None, float | None] = (None, None)
        self._playing = False
        self._speed = 1.0
        self._audio_slot = 0
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._timer.start()

    # ---- 내부 ----
    def _players(self):
        return [(i, p) for i, p in enumerate(self.canvas.players()) if p is not None and p.source is not None]

    def _target(self, i: int, p, t: float) -> float:
        return max(0.0, t + self.offsets[i] / p.fps)

    # ---- 상태 ----
    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def time(self) -> float:
        """공통 시계(초). 기준은 첫 번째로 불러온 슬롯."""
        ps = self._players()
        if not ps:
            return 0.0
        i, p = ps[0]
        return max(0.0, p.time_pos - self.offsets[i] / p.fps)

    @property
    def duration(self) -> float:
        ps = self._players()
        return max((p.duration for _, p in ps), default=0.0)

    @property
    def fps(self) -> float:
        ps = self._players()
        return ps[0][1].fps if ps else 24.0

    @property
    def frame(self) -> int:
        """기준 슬롯의 현재 프레임(0 기준)"""
        ps = self._players()
        return ps[0][1].frame if ps else 0

    @property
    def frame_count(self) -> int:
        ps = self._players()
        return max((p.frame_count for _, p in ps), default=0)

    @property
    def speed(self) -> float:
        return self._speed

    # ---- 제어 ----
    def play(self):
        ps = self._players()
        if not ps:
            return
        if all(p.eof for _, p in ps):
            self.seek_time(0.0)
        self._align(self.time)
        for _, p in ps:
            p.play()
        self._playing = True
        self.changed.emit()

    def pause(self):
        for _, p in self._players():
            p.pause()
        self._playing = False
        self.changed.emit()

    def toggle(self):
        self.pause() if self._playing else self.play()

    def _align(self, t: float):
        for i, p in self._players():
            p.seek(self._target(i, p, t))

    def seek_time(self, t: float):
        self._align(max(0.0, t))
        self.changed.emit()

    def seek_frame(self, n: int):
        self.seek_time(max(0.0, n - 0.25) / self.fps)  # mpv 는 프레임 사이 시각이면 다음 프레임을 보여 준다

    def step(self, delta: int):
        """프레임 단위 이동(정지 상태로 만든다). ±1 은 mpv 프레임 스텝, 그 이상은 탐색."""
        if self._playing:
            self.pause()
        if abs(delta) == 1:
            for _, p in self._players():
                p.step(delta)
        else:
            self.seek_time(self.time + delta / self.fps)
        self.changed.emit()

    def seek_relative(self, seconds: float):
        self.seek_time(self.time + seconds)

    def set_speed(self, v: float):
        self._speed = max(0.1, min(8.0, float(v)))
        for _, p in self._players():
            p.speed = self._speed

    def set_offset(self, slot: int, frames: int):
        """슬롯의 프레임 오프셋을 바꾸고 즉시 다시 맞춘다."""
        t = self.time
        self.offsets[slot] = int(frames)
        self._align(t)

    def nudge_offset(self, slot: int, delta: int):
        self.set_offset(slot, self.offsets[slot] + delta)

    def set_loop(self, on: bool):
        self.loop = bool(on)

    def set_ab(self, a: float | None, b: float | None):
        self.ab = (a, b)

    def clear_ab(self):
        self.ab = (None, None)

    def set_audio_slot(self, slot: int):
        """소리는 선택한 슬롯 하나만."""
        self._audio_slot = slot
        for i, p in enumerate(self.canvas.players()):
            if p is not None:
                p.set_mute(i != slot)

    def apply_new_player(self, slot: int):
        """새로 불러온 슬롯에 현재 배속·음소거 설정과 위치를 적용."""
        p = self.canvas.players()[slot]
        if p is None:
            return
        p.speed = self._speed
        p.set_mute(slot != self._audio_slot)
        p.set_loop(False)

    # ---- 주기 처리: 드리프트 보정·반복 ----
    def tick(self):
        ps = self._players()
        if ps and self._playing:
            if all(p.eof for _, p in ps):
                if self.loop:
                    self.seek_time(self.ab[0] or 0.0)
                    for _, p in ps:
                        p.play()
                else:
                    self._playing = False
            else:
                t = self.time
                a, b = self.ab
                if a is not None and b is not None and b > a and t >= b:
                    self.seek_time(a)
                else:
                    (i0, _), rest = ps[0], ps[1:]
                    for i, p in rest:
                        if p.eof or p.source is None:
                            continue
                        if abs(p.time_pos - self._target(i, p, t)) > max(2.5 / p.fps, 0.08):
                            p.seek(self._target(i, p, t))
        self.changed.emit()
