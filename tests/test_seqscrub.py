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
