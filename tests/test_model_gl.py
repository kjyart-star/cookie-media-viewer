"""3D 그리기를 실제 OpenGL 로 확인(별도 프로세스, 숨김 창). GL 이 없는 환경에서는 건너뛴다."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    d = tmp_path_factory.mktemp("m3d")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env |= {"CMV_TEST_HIDE": "1", "ONEVIEW_SETTINGS_DIR": str(d / "s"), "ONEVIEW_THUMB_DIR": str(d / "t"), "ONEVIEW_CACHE_DIR": str(d / "c")}
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("model_gl_probe.py"))], capture_output=True, text=True, timeout=120, env=env)
    lines = [x for x in r.stdout.splitlines() if x.startswith("{")]
    if not lines:
        if r.returncode and "GL" in r.stderr + r.stdout:
            pytest.skip("GL 을 쓸 수 없음")
        raise AssertionError(f"종료 {r.returncode}\n{r.stderr[-2000:]}")
    out = json.loads(lines[-1])
    if not out["gl"]:
        pytest.skip("GL 4.1 컨텍스트를 만들 수 없음")
    return out


def near(a, b, tol=12):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def test_texture_is_upright_and_exact(probe):
    """왼쪽 위 빨강, 오른쪽 위 초록, 왼쪽 아래 파랑, 오른쪽 아래 흰색 — 위아래·좌우·색이 그대로"""
    for key in ("corners", "corners_strips"):
        for got, want in zip(probe[key], ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255))):
            assert near(got, want), (key, probe[key])


def test_far_texture_is_smooth(probe):
    """축소판이 없거나 비면 바둑판이 얼룩덜룩하거나 까맣게 나온다. 색 공간까지 맞으면 188 근처의 고른 회색"""
    lo, hi = probe["far_checker"]
    assert hi - lo <= 6 and 175 <= lo <= hi <= 200, probe["far_checker"]


def test_single_sided_material_hides_back(probe):
    assert probe["back_culled"]


def test_render_from_worker_thread(probe):
    assert probe["thread"] and near(probe["thread"][0], (255, 0, 0))


def test_lives_with_video_canvas(probe):
    assert probe["canvas_ready"] and probe["size_ok"]


def test_pick_returns_surface_point(probe):
    assert probe["pick_center"] == [0, 0, 0] and near(probe["pick_side"], (0.5, 0.25, 0), 0.02) and probe["pick_empty"]


def test_modes_and_backgrounds(probe):
    m, b = probe["modes"], probe["bgs"]
    assert near(m["material"], (255, 0, 0)) and max(m["clay"]) - min(m["clay"]) < 25 and 110 < m["clay"][0] < 235      # 클레이는 색이 없다
    assert m["wire"] != m["material"]
    assert b["dark"][0] < 40 < b["mid"][0] < 120 < b["light"][0]


def test_draws_only_when_needed(probe):
    assert probe["idle_frames"] == 0 and probe["spin_frames"] > 15 and probe["cleared"]
