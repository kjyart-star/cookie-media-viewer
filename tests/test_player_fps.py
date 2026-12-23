"""Player.measured_fps 계산(표본을 직접 넣어 검증). 창·GL 없이 headless mpv 만 쓴다."""
import time

import pytest

mpv = pytest.importorskip("mpv")


def _player():
    from oneview.player import Player
    return Player(headless=True)


def test_measured_fps_from_samples():
    p = _player()
    try:
        assert p.measured_fps == 0.0  # 정지 중
        p.m.pause = False
        p.m._exp.clear()
        now = time.monotonic()
        # 0.8초 동안 24fps 로 진행(기본 fps 24 = DEFAULT_FPS)
        p.m._tp.extend((now - 0.8 + i / 24, i / 24) for i in range(20))
        fps = p.measured_fps
        assert fps is not None and 22 < fps < 26
        # 절반 속도로 진행하면 12fps
        p.m._tp.clear()
        p.m._tp.extend((now - 0.8 + i / 24, i / 48) for i in range(20))
        assert 10 < p.measured_fps < 14
        # 탐색(되돌림)이 끼면 그 뒤 표본만 쓴다
        p.m._tp.clear()
        p.m._tp.extend((now - 0.9 + i / 24, 100.0 + i / 24) for i in range(5))
        p.m._tp.extend((now - 0.5 + i / 24, i / 24) for i in range(10))
        assert 22 < p.measured_fps < 26
        p.m._tp.clear()
        assert p.measured_fps is None  # 표본 없음
    finally:
        p._mpv.terminate()


def test_framedrop_value_and_defaults():
    from oneview import player
    assert player.framedrop_value(True) == "no" and player.framedrop_value(False) == "vo"
    assert player.FRAME_ALL == {"seq": True, "video": False}     # 시퀀스 기본 = 모든 프레임, 영상 기본 = 실시간


def test_step_back_moves_exactly_one_frame(tmp_path):
    """뒤로 한 프레임은 정확 탐색으로 처리한다(mpv frame-back-step 보다 빠름). 연속으로 눌러도 한 번에 한 프레임씩 정확히 물러난다."""
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    f = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "60", str(f)], check=True)
    p = _player()
    try:
        p.load(f)
        end = time.monotonic() + 10
        while time.monotonic() < end and not (p.has_media and p.duration > 0):
            time.sleep(0.05)
        assert p.duration > 0
        p.seek_frame(40)
        time.sleep(0.6)
        assert p.frame == 40
        for want in (39, 38, 37):
            p._seeking = 0.0                       # 창이 없어 render 가 안 불리므로 탐색 끝 표시를 직접 지운다
            p.step(-1)
            end = time.monotonic() + 5
            while time.monotonic() < end and p.frame != want:
                time.sleep(0.02)
            assert p.frame == want
        p.seek_frame(0)
        time.sleep(0.5)
        p._seeking = 0.0
        p.step(-1)                                 # 첫 프레임에서는 더 물러나지 않는다
        time.sleep(0.4)
        assert p.frame == 0
    finally:
        p._mpv.terminate()
