"""타임라인을 끄는 동안 시퀀스는 가리킨 프레임을 그대로 보여 줘야 한다(한 칸 앞이 보였다가 놓으면 튀는 깜박임). 창·GL 없이 headless mpv."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")

mpv = pytest.importorskip("mpv")


def _wait(app, cond, timeout=10.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def test_scrub_shows_the_pointed_sequence_frame(tmp_path):
    from PIL import Image
    from PySide6.QtWidgets import QApplication

    from oneview.media import detect_sequence
    from oneview.player import Player
    from oneview.sync import SyncController

    app = QApplication.instance() or QApplication([])
    for n in range(1, 13):
        Image.new("RGB", (64, 36), (n * 20, 0, 0)).save(tmp_path / f"fr_{n:04d}.png")
    p = Player(headless=True)

    class _Canvas:
        def players(self):
            return [p, None, None, None]

    s = SyncController(_Canvas())
    try:
        p.load(detect_sequence(tmp_path / "fr_0001.png"), 24.0)
        assert _wait(app, lambda: p.duration > 0 and p.m.time_pos is not None)
        s.scrub_begin()
        for n in (5, 6, 7, 6, 2, 11):      # 앞·뒤로 한 칸씩, 건너뛰기
            s.scrub_to((n - 0.25) / s.fps)   # 조작 막대가 넘기는 시각(Controls._t)
            assert _wait(app, lambda: p.frame == n, 3.0), f"가리킨 {n}, 보이는 {p.frame}"
            time.sleep(0.1)
            app.processEvents()
            assert p.frame == n
    finally:
        s._timer.stop()
        p.free()


def _open(app, folder, count):
    from PIL import Image

    from oneview.media import detect_sequence
    from oneview.player import Player

    folder.mkdir()
    for n in range(count):
        Image.new("RGB", (64, 36), (n * 8, 0, 0)).save(folder / f"fr_{n:04d}.png")
    p = Player(headless=True)
    p.load(detect_sequence(folder / "fr_0000.png"), 24.0)
    assert _wait(app, lambda: p.duration > 0 and p.m.time_pos is not None)
    return p


def _settles(app, players, want):
    """화면 위치가 want 에 닿고, 조금 지나도 그대로인가(밀린 이동이 뒤늦게 실행되지 않음)"""
    ok = _wait(app, lambda: [p.frame for p in players] == want, 5.0)
    end = time.monotonic() + 0.4
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert ok and [p.frame for p in players] == want, f"원함 {want}, 보임 {[p.frame for p in players]}"


def test_rapid_steps_move_exactly_and_do_not_replay_after_seek(tmp_path):
    from PySide6.QtWidgets import QApplication

    from oneview.sync import SyncController

    app = QApplication.instance() or QApplication([])
    p = _open(app, tmp_path / "a", 30)

    class _Canvas:
        def players(self):
            return [p, None, None, None]

    s = SyncController(_Canvas())
    try:
        for _ in range(20):
            s.step(1)
        _settles(app, [p], [20])
        for _ in range(15):
            s.step(-1)
        _settles(app, [p], [5])
        for _ in range(10):            # 처음을 넘겨 눌러도 0 에서 멈추고, 한 번 앞으로면 1
            s.step(-1)
        s.step(1)
        _settles(app, [p], [1])
        for _ in range(40):            # 끝
            s.step(1)
        s.step(-1)
        _settles(app, [p], [28])
        for _ in range(10):            # 연타 직후 다른 곳을 누름
            s.step(-1)
        s.seek_frame(25)
        _settles(app, [p], [25])
        s.step(-1)
        _settles(app, [p], [24])
        s.step(-10)                    # 여러 칸(Shift+←)
        s.step(-10)
        _settles(app, [p], [4])
    finally:
        s._timer.stop()
        p.free()


def test_steps_keep_two_sequences_together_past_the_shorter_end(tmp_path):
    from PySide6.QtWidgets import QApplication

    from oneview.sync import SyncController

    app = QApplication.instance() or QApplication([])
    a, b = _open(app, tmp_path / "a", 30), _open(app, tmp_path / "b", 10)

    class _Canvas:
        def players(self):
            return [a, b, None, None]

    s = SyncController(_Canvas())
    try:
        for _ in range(20):
            s.step(1)
        _settles(app, [a, b], [20, 9])
        for _ in range(15):
            s.step(-1)
        _settles(app, [a, b], [5, 5])
    finally:
        s._timer.stop()
        a.free()
        b.free()
