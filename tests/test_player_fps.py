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
