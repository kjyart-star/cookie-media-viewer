"""타임라인을 끄는 동안 영상도 가리킨 프레임을 보여 줘야 한다(키프레임 탐색이면 GOP 가 긴 영상은 그림이 안 바뀌고 번호가 튄다). 창·GL 없이 headless mpv."""
import os
import shutil
import subprocess
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")

mpv = pytest.importorskip("mpv")
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 필요")


def _wait(app, cond, timeout=10.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def rig(tmp_path):
    from PySide6.QtWidgets import QApplication

    from oneview.player import Player
    from oneview.sync import SyncController

    app = QApplication.instance() or QApplication([])
    clip = tmp_path / "gop.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=5",
                    "-c:v", "libx264", "-g", "250", "-keyint_min", "250", "-sc_threshold", "0", "-bf", "3",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    p = Player(headless=True)

    class _Canvas:
        def players(self):
            return [p, None, None, None]

    s = SyncController(_Canvas())
    p.load(clip)
    assert _wait(app, lambda: p.duration > 0 and p.m.time_pos is not None)
    yield app, s, p
    s._timer.stop()
    p.free()


def _t(s, n):
    return max(0.0, n - 0.25) / s.fps   # 조작 막대가 넘기는 시각(Controls._t)


def test_scrub_shows_the_pointed_video_frame(rig):
    app, s, p = rig
    s.scrub_begin()
    for n in (30, 60, 90, 45, 12, 110):
        s.scrub_to(_t(s, n))
        assert s.frame == n, "번호는 화면이 따라오기 전에도 마우스 위치의 목표"
        assert _wait(app, lambda: abs(p.time_pos * p.fps - n) < 0.5, 3.0), f"가리킨 {n}, 보이는 {p.time_pos * p.fps:.1f}"
        time.sleep(0.05)
        app.processEvents()
        assert s.frame == n
    s.scrub_end(_t(s, 70))
    assert _wait(app, lambda: p.frame == 70, 3.0), p.frame
    assert s.frame == 70 and not s.playing


def _log(p):
    calls = []
    for name in ("seek", "seek_fast"):
        def wrap(sec, name=name, orig=getattr(p, name)):
            calls.append((name, round(sec, 2)))
            orig(sec)
        setattr(p, name, wrap)
    return calls


def test_fast_sweep_over_a_long_video_uses_keyframes_without_going_back(rig, tmp_path):
    """긴 영상을 빠르게 훑으면 키프레임(GOP 10초). 앞으로는 마지막 정확 위치에서 12초 넘게 간 뒤에만(그림이 뒤로 튀지 않게),
    마우스가 멈추거나 놓으면 가리킨 프레임을 정확히."""
    app, s, p = rig
    clip = tmp_path / "long.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=90",
                    "-c:v", "libx264", "-preset", "veryfast", "-g", "240", "-keyint_min", "240", "-sc_threshold", "0",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    p.load(clip)
    assert _wait(app, lambda: p.duration > 80 and p.m.time_pos is not None)
    calls = _log(p)

    s.scrub_begin()
    s.scrub_to(5.0)                     # 누르기: 정확
    assert _wait(app, lambda: abs(p.time_pos - 5.0) < 0.1)
    s.scrub_to(9.0)                     # 빠르게 앞으로, 아직 12초 안: 보내지 않는다
    s.scrub_to(13.0)
    assert calls == [("seek", 5.0)] and s.frame == 312, (calls, s.frame)
    s.scrub_to(27.0)                    # 벗어난 뒤: 키프레임(20초)
    assert calls[-1] == ("seek_fast", 27.0)
    assert _wait(app, lambda: abs(p.time_pos - 20.0) < 0.1), p.time_pos
    assert _wait(app, lambda: calls[-1] == ("seek", 27.0), 2.0), "멈추면 정확 탐색"
    assert _wait(app, lambda: abs(p.time_pos - 27.0) < 0.1), p.time_pos

    s.scrub_to(24.0)                    # 빠르게 뒤로: 바로 키프레임
    assert calls[-1] == ("seek_fast", 24.0)
    s.scrub_to(23.5)                    # 천천히 더 뒤로: 그림이 앞으로 튀지 않게 키프레임 유지
    assert calls[-1] == ("seek_fast", 23.5)
    s.scrub_end(23.5)
    assert calls[-1] == ("seek", 23.5)
    assert _wait(app, lambda: abs(p.time_pos - 23.5) < 0.1 and s.frame == 564), p.time_pos

    s.scrub_begin()                     # 앞 끌기의 훑기 상태가 남지 않는다
    s.scrub_to(40.0)
    s.scrub_to(40.5)
    assert [c[0] for c in calls[-2:]] == ["seek", "seek"]
    s.scrub_end()


def test_short_video_is_always_exact(rig):
    app, s, p = rig
    calls = _log(p)
    s.scrub_begin()
    for t in (4.0, 1.0, 4.5, 0.2):
        s.scrub_to(t)
    assert [c[0] for c in calls] == ["seek"] * 4
    s.scrub_end()


def test_release_keeps_the_number_and_does_not_realign_to_an_old_position(rig):
    """재생 중에 끌었다 놓으면: 번호는 놓은 곳 그대로(화면이 따라오기 전의 옛 목표로 튀지 않음), 다른 칸을 옛 위치로 되돌리지 않고 이어 재생"""
    from oneview.player import Player

    app, s, p = rig
    q = Player(headless=True)
    try:
        q.load(p.source)
        assert _wait(app, lambda: q.duration > 0 and q.m.time_pos is not None)
        s.canvas.players = lambda: [p, q, None, None]
        s.play()
        assert _wait(app, lambda: p.frame > 3)
        s.scrub_begin()
        s.scrub_to(_t(s, 100))
        assert _wait(app, lambda: q.frame == 100, 3.0)
        sent = []
        orig = q.seek
        q.seek = lambda sec: (sent.append(sec), orig(sec))
        s.scrub_end(_t(s, 48))       # 놓는 순간에는 두 칸 모두 아직 100 을 보여 준다
        assert s.playing and s.frame == 48, s.frame
        assert [round(x * s.fps) for x in sent] == [48], sent
        seen = []
        assert _wait(app, lambda: seen.append(s.frame) or s.frame > 60, 5.0)
        assert min(seen) >= 48 and max(seen[:3]) < 60, seen[:10]
    finally:
        q.free()
