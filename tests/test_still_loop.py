"""비교 묶음에서 정지 이미지와 영상이 함께 있을 때: 영상이 끝나면 한 개 반복·핑퐁·멈춤이 영상 기준으로 동작한다.
이미지는 끝나지 않으므로(eof 가 안 옴) 예전에는 영상이 끝에서 멈춘 채 반복되지 않았다. 실제 headless mpv 로 돌린다."""
import os
import shutil
import subprocess
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import pytest

pytest.importorskip("mpv")


def _pump(app, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def _wait(app, cond, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return bool(cond())


class _Canvas:
    active_slot = 0

    def __init__(self, players):
        self._p = list(players) + [None] * (4 - len(players))

    def players(self):
        return self._p


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def media(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    from PIL import Image
    v = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=24:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(v)],
                   check=True)
    i = tmp_path / "still.png"
    Image.new("RGB", (320, 180), (200, 40, 40)).save(i)
    return {"v": v, "i": i}


def _build(app, media, kinds):
    """kinds 순서대로 슬롯을 만든다('v' 영상 1초, 'i' 정지 png). 돌려준 것: (SyncController, [Player...])"""
    from oneview.player import Player
    from oneview.sync import SyncController
    ps = []
    for k in kinds:
        p = Player(headless=True)
        p.load(media[k], 24.0)
        ps.append(p)
    s = SyncController(_Canvas(ps))
    assert _wait(app, lambda: all(p.duration > 0 for p, k in zip(ps, kinds) if k == "v"), 10)
    _pump(app, 0.1)
    return s, ps


def _close(s, ps):
    s._timer.stop()
    s._rev_timer.stop()
    for p in ps:
        p.free()


MIXED = [("i", "v"), ("v", "i")]   # 정지 이미지가 첫 칸 / 둘째 칸


@pytest.mark.parametrize("kinds", MIXED)
def test_loop_one_repeats_video_beside_still(app, media, kinds):
    s, ps = _build(app, media, kinds)
    try:
        v = ps[kinds.index("v")]
        s.set_loop(True)
        s.start()
        _pump(app, 0.6)
        assert v.time_pos > 0.3, f"영상이 앞으로 가지 않는다(시각 {v.time_pos:.2f})"
        reached = looped = False
        end = time.monotonic() + 5
        while time.monotonic() < end and not looped:
            app.processEvents()
            time.sleep(0.01)
            if v.time_pos > 0.8:
                reached = True
            looped = reached and v.time_pos < 0.3
        assert looped, "영상 끝에서 처음으로 되돌아가지 않았다"
        _pump(app, 0.4)
        assert s.playing and v.time_pos > 0.1
    finally:
        _close(s, ps)


@pytest.mark.parametrize("kinds", MIXED + [("v", "v")])
def test_no_repeat_stops_once(app, media, kinds):
    s, ps = _build(app, media, kinds)
    try:
        ended = []
        s.ended.connect(lambda: ended.append(1))
        s.start()
        _wait(app, lambda: bool(ended), 5)
        _pump(app, 0.5)
        assert ended == [1], f"끝 신호 {len(ended)}번"
        assert not s.playing
    finally:
        _close(s, ps)


@pytest.mark.parametrize("kinds", MIXED + [("v", "v")])
def test_pingpong_turns_back_beside_still(app, media, kinds):
    """끝에서 거꾸로 뒤집기까지만 본다. headless mpv 는 역방향 재생 중 시각이 움직이지 않아(두 영상끼리도 동일) 되돌아오는 구간은 여기서 못 본다."""
    s, ps = _build(app, media, kinds)
    try:
        s.set_pingpong(True)
        s.start()
        assert _wait(app, lambda: s.direction == -1, 5), "끝에서 거꾸로 돌지 않았다"
        assert s.playing
    finally:
        _close(s, ps)


@pytest.mark.parametrize("kinds", MIXED)
def test_time_and_seek_follow_video(app, media, kinds):
    s, ps = _build(app, media, kinds)
    try:
        v = ps[kinds.index("v")]
        s.seek_time(0.5)
        assert _wait(app, lambda: abs(v.time_pos - 0.5) < 0.05, 3)
        assert s.time == pytest.approx(0.5, abs=0.05), "공통 시계가 정지 이미지 쪽을 본다"
        assert s.duration == pytest.approx(1.0, abs=0.05)
        assert s.fps == pytest.approx(24.0, abs=0.5)
    finally:
        _close(s, ps)


@pytest.mark.parametrize("kinds", MIXED)
def test_relink_keeps_video_clock(app, media, kinds):
    s, ps = _build(app, media, kinds)
    try:
        v = ps[kinds.index("v")]
        s.seek_time(0.5)
        assert _wait(app, lambda: abs(v.time_pos - 0.5) < 0.05, 3)
        s.set_linked(False)
        s.set_linked(True)
        assert s.time == pytest.approx(0.5, abs=0.05)
    finally:
        _close(s, ps)


def test_two_stills_do_not_end(app, media):
    """이미지끼리는 예전처럼 끝나지 않고 그냥 재생 상태로 남는다"""
    s, ps = _build(app, media, ("i", "i"))
    try:
        ended = []
        s.ended.connect(lambda: ended.append(1))
        s.start()
        _pump(app, 1.2)
        assert s.playing and not ended
    finally:
        _close(s, ps)
