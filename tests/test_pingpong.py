"""핑퐁 반복: 방향 결정(순수 함수)과 SyncController 의 끝·처음·A-B 구간 뒤집기(가짜 슬롯)"""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import QCoreApplication

from oneview.media import Sequence
from oneview.sync import SyncController, pingpong_turn


def test_pingpong_turn_pure():
    assert pingpong_turn(5.0, 1, 0.0, 5.0) == -1          # 끝에 닿음 -> 거꾸로
    assert pingpong_turn(4.0, 1, 0.0, 5.0) == 1            # 중간 -> 그대로
    assert pingpong_turn(0.0, -1, 0.0, 5.0) == 1           # 처음에 닿음 -> 다시 정방향
    assert pingpong_turn(2.0, -1, 0.0, 5.0) == -1
    assert pingpong_turn(4.97, 1, 0.0, 5.0, eps=0.04) == -1  # 허용 오차(반 프레임)
    assert pingpong_turn(1.0, 1, 1.0, 3.0) == 1 and pingpong_turn(3.0, 1, 1.0, 3.0) == -1   # A-B 구간 안에서
    assert pingpong_turn(1.0, -1, 1.0, 3.0) == 1


class FakePlayer:
    def __init__(self, n=48, fps=24.0):
        self.source = Sequence(Path("/x"), "s", "_", ".png", 4, list(range(1, n + 1)), {})
        self.fps, self.frame_count, self.duration = fps, n, n / fps
        self.time_pos, self.eof, self.paused, self.dir, self.speed = 0.0, False, True, 1, 1.0
        self.seeks = []

    def play(self): self.paused = False
    def pause(self): self.paused = True
    def seek(self, t): self.time_pos = t; self.seeks.append(t)
    def set_direction(self, d): self.dir = d
    @property
    def frame(self): return round(self.time_pos * self.fps)


class FakeCanvas:
    active_slot = 0
    def __init__(self, p): self.p = p
    def players(self): return [self.p, None, None, None]


@pytest.fixture
def sync():
    QCoreApplication.instance() or QCoreApplication([])
    p = FakePlayer()
    s = SyncController(FakeCanvas(p))
    s.set_pingpong(True)
    yield s, p
    s._timer.stop()
    s._rev_timer.stop()


def test_sync_flips_at_end_then_at_start(sync):
    s, p = sync
    s.start()
    p.time_pos, p.eof = p.duration - 1 / 24, True           # 끝에 닿음
    s.tick()
    assert s.direction == -1 and s.playing and p.dir == -1 and s._rev_timer.isActive()
    p.eof = False
    s._rev_clock.start()                                      # 처음 가까이 갔다고 치고
    s._rev_t0 = 0.0
    s._rev_step()
    assert s.direction == 1 and s.playing and not p.paused and not s._rev_timer.isActive()   # 다시 정방향


def test_sync_flips_inside_ab_range(sync):
    s, p = sync
    s.set_ab(1.0, 1.5)
    s.start()
    p.time_pos = 1.5                                         # B 에 닿음
    s.tick()
    assert s.direction == -1 and abs(p.time_pos - 1.5) < 0.1
    s._rev_t0 = 1.0                                          # A 에 닿음
    s._rev_clock.start()
    s._rev_step()
    assert s.direction == 1 and p.seeks[-1] == pytest.approx(1.0, abs=0.05)


def test_without_pingpong_stops_at_end(sync):
    s, p = sync
    s.set_pingpong(False)
    s.start()
    p.time_pos, p.eof = p.duration, True
    s.tick()
    assert not s.playing and s.direction == 1
